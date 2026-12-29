import { useJobStore } from '../../stores/jobStore';
import { useEffect, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { call } from '../../rpc/client';
import { AtlasRegion } from './AtlasRegion';
import type {
  TextureAsset,
  TextureDetail,
  TextureRule,
  TextureDraft,
  TextureFrame,
  TextureSlot,
} from '../../rpc/schema';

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
};
let selected: TextureDetail | undefined;
let queue = Promise.resolve();
function Thumbnail({ row }: { row: TextureAsset }) {
  const [src, set] = useState('');
  useEffect(() => {
    let alive = true;
    queue = queue
      .then(async () => {
        if (!alive) return;
        const image = await call('textures.thumbnail', {
          assetId: row.assetId,
          version: row.version,
          limit: 84,
        });
        if (alive) set(image);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [row]);
  return src ? (
    <img width="52" height="52" src={src} alt="" />
  ) : (
    <span className="tx-placeholder">◇</span>
  );
}
export function Resources({
  bind,
  append,
  draft,
  fail,
}: {
  draft: TextureDraft;
  bind: (rule: TextureRule, preview?: string) => void;
  append: (rules: TextureRule[], rows: TextureFrame[]) => void;
  fail: (msg: string) => void;
}) {
  const [filter, set] = useState({ ...filters });
  const [versions, setVersions] = useState<{ version: string; current: boolean; label: string }[]>(
    [],
  );
  const current = versions.find((v) => v.current)?.version;
  const historical = !!filter.version && filter.version !== current;
  useEffect(() => {
    let active = true;
    void call('textures.versions')
      .then((v) => {
        if (!active) return;
        setVersions(v);
        if (filters.version && !v.some((item) => item.version === filters.version))
          change({ version: '' });
        if (
          selected &&
          selected.version !== (filters.version || v.find((item) => item.current)?.version)
        ) {
          selected = undefined;
          select(undefined);
        }
      })
      .catch((e) => {
        if (active) fail(String(e));
      });
    return () => {
      active = false;
    };
  }, []);
  const [rows, show] = useState<TextureAsset[]>([]);
  const [detail, select] = useState(selected);
  const [checked, check] = useState<TextureAsset[]>([]);
  const [targets, review] = useState<TextureAsset[]>([]);
  const [more, next] = useState(false);
  const [favorites, save] = useState<string[]>(() =>
    JSON.parse(localStorage.getItem('textures-stars') || '[]'),
  );
  const [recent, remember] = useState<string[]>(() =>
    JSON.parse(localStorage.getItem('textures-recent') || '[]'),
  );
  const [slots, setSlots] = useState<TextureSlot[]>([]);
  const [materialFrame, choose] = useState('');
  useEffect(() => {
    let alive = true;
    setSlots([]);
    if (!historical && detail && ['character', 'weapon'].includes(detail.category))
      void call('textures.material', { assetId: detail.assetId, version: detail.version })
        .then((v) => {
          if (alive && Array.isArray(v)) setSlots(v);
        })
        .catch((e) => fail(String(e)));
    return () => {
      alive = false;
    };
  }, [detail, historical]);
  async function exportMaterial(selection: TextureSlot) {
    const frame = draft.rows.find((f) => f.id === materialFrame);
    if (!detail || !frame) return;
    if (!confirm(`在官方模型副本中替换 ${selection.texture}，所有引用这张图的槽位都会变化。确认？`))
      return;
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
      if (!Array.isArray(result)) fail(`已导出 ${result.path}`);
    } catch (e) {
      fail(String(e));
    }
  }
  const ref = useRef<HTMLDivElement>(null);
  const request = useRef(0);
  const list = useVirtualizer({
    count: rows.length,
    getScrollElement: () => ref.current,
    estimateSize: () => 70,
    overscan: 2,
    initialOffset: filters.scroll,
  });
  function change(p: Partial<typeof filters>) {
    if (p.version !== undefined) {
      load.current++;
      selected = undefined;
      select(undefined);
      show([]);
      check([]);
    }
    Object.assign(filters, p, { scroll: 0 });
    set({ ...filters });
    ref.current?.scrollTo(0, 0);
  }
  async function search(offset = 0) {
    const id = ++request.current;
    try {
      const { query, category, kind } = filter;
      const subset = filter.recent ? recent : filter.favorites ? favorites : undefined;
      const data = await call('textures.search', {
        query,
        category,
        kind,
        version: filter.version || undefined,
        width: Number(filter.width) || undefined,
        height: Number(filter.height) || undefined,
        offset,
        ids: subset?.map((v) => Number(v.split(':')[1])),
      });
      if (id !== request.current) return;
      const items = subset
        ? data.filter((r) => subset.includes(r.version + ':' + r.assetId))
        : data;
      show((old) => (offset ? [...old, ...items] : items));
      next(data.length === 60);
    } catch (e) {
      fail(String(e));
    }
  }
  useEffect(() => {
    const timer = setTimeout(() => void search(), 250);
    return () => {
      clearTimeout(timer);
      request.current++;
    };
  }, [filter]);
  const load = useRef(0);
  async function open(row: TextureAsset, atlas = false, manual?: TextureFrame['region']) {
    const id = ++load.current;
    try {
      const data = await call('textures.detail', {
        version: row.version,
        assetId: row.assetId,
        atlas,
        allowManual: true,
        manual,
      });
      if (load.current === id) {
        const key = data.version + ':' + data.assetId;
        const history = [key, ...recent.filter((v) => v !== key)].slice(0, 60);
        remember(history);
        localStorage.setItem('textures-recent', JSON.stringify(history));
        selected = data;
        select(data);
      }
    } catch (e) {
      fail(String(e));
    }
  }
  const jobId = useJobStore((s) => s.order.find((id) => s.jobs[id]?.kind === 'textures') || '');
  const job = useJobStore((s) => s.jobs[jobId]);
  useEffect(() => {
    if (job?.artifacts?.operation === 'measure') void search();
  }, [job?.artifacts?.report]);
  async function batch(measure = false, retry?: string) {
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
        label: measure ? '读取贴图尺寸' : '导出贴图原图',
        kind: 'textures',
      });
    } catch (e) {
      fail(String(e));
    }
  }
  const star = detail?.version + ':' + detail?.assetId;
  if (targets.length)
    return <BatchReview {...{ targets, draft, append, fail }} cancel={() => review([])} />;
  return (
    <div className="tx-grid">
      <aside className="tx-scroll">
        {Object.entries({
          ui: '游戏 UI',
          character: '角色',
          weapon: '武器',
          scene: '场景材质',
        }).map(([category, title]) => (
          <button
            key={category}
            aria-pressed={category === filter.category}
            onClick={() => change({ category })}
          >
            {title}
          </button>
        ))}
        <hr />
        <button
          aria-pressed={filter.favorites}
          onClick={() => change({ favorites: !filter.favorites, recent: false })}
        >
          ☆ 收藏
        </button>
        <button
          aria-pressed={filter.recent}
          onClick={() => change({ recent: !filter.recent, favorites: false })}
        >
          最近使用
        </button>
        {filter.category === 'ui' && (
          <>
            {Object.entries({
              activity: '活动',
              signin: '签到',
              mainhud: '主界面',
              gacha: '卡池',
              shop: '商店',
              avatar: '头像',
              portrait: '立绘',
              icon: '图标',
            }).map(([query, label]) => (
              <button
                key={query}
                aria-pressed={filter.query === query}
                onClick={() => change({ query: filter.query === query ? '' : query })}
              >
                {label}
              </button>
            ))}
          </>
        )}
      </aside>
      <section className="tx-column">
        <div className="tx-line">
          <select
            aria-label="游戏资源版本"
            value={filter.version}
            onChange={(e) => change({ version: e.target.value })}
          >
            <option value="">当前索引 {versions.find((v) => v.current)?.label}</option>
            {versions
              .filter((v) => !v.current)
              .map((v) => (
                <option key={v.version} value={v.version}>
                  历史 · {v.label}
                </option>
              ))}
          </select>
          <input
            type="number"
            min="1"
            placeholder="宽"
            aria-label="资源宽度"
            value={filter.width}
            onChange={(e) => change({ width: e.target.value })}
          />
          ×
          <input
            type="number"
            min="1"
            placeholder="高"
            aria-label="资源高度"
            value={filter.height}
            onChange={(e) => change({ height: e.target.value })}
          />
        </div>
        <small>
          {historical
            ? '历史版本只可浏览已有缓存。'
            : '按已读取的尺寸筛选。可先搜索，再读取结果尺寸。'}
        </small>
        <div className="tx-line">
          <input
            value={filter.query}
            placeholder="名称、路径、角色或活动"
            onChange={(e) => change({ query: e.target.value })}
          />
          <select value={filter.kind} onChange={(e) => change({ kind: e.target.value })}>
            <option value="">全部类型</option>
            <option>Sprite</option>
            <option>Texture2D</option>
          </select>
        </div>
        <div
          ref={ref}
          className="tx-scroll"
          onScroll={(e) => {
            filters.scroll = e.currentTarget.scrollTop;
          }}
        >
          <div style={{ height: list.getTotalSize(), position: 'relative' }}>
            {list.getVirtualItems().map((v) => {
              const row = rows[v.index];
              const on = checked.some((r) => r.assetId === row.assetId);
              return (
                <div
                  key={row.version + ':' + row.assetId}
                  className="tx-result"
                  style={{ transform: `translateY(${v.start}px)` }}
                >
                  <input
                    type="checkbox"
                    checked={on}
                    onChange={() =>
                      check(
                        on ? checked.filter((r) => r.assetId !== row.assetId) : [...checked, row],
                      )
                    }
                  />
                  <button
                    title={row.target}
                    aria-pressed={detail?.assetId === row.assetId}
                    onClick={() => open(row)}
                  >
                    <Thumbnail row={row} />
                    <span>
                      {row.name || row.target}
                      <small>
                        {row.kind} · {row.width ? `${row.width} × ${row.height} · ` : ''}
                        {row.pathId}
                      </small>
                    </span>
                  </button>
                </div>
              );
            })}
          </div>
          {more && <button onClick={() => search(rows.length)}>加载更多</button>}
        </div>
        {job?.error && <small>{job.error}</small>}
        {job?.artifacts?.report && (
          <button onClick={() => call('app.openPath', { path: job.artifacts!.report })}>
            打开报告 · 失败 {job.artifacts.failed}
          </button>
        )}
        {job?.artifacts?.retry && Number(job.artifacts.pending) > 0 && (
          <button
            onClick={() => batch(job.artifacts?.operation === 'measure', job.artifacts?.retry)}
          >
            重试失败及未完成项 ({job.artifacts.pending})
          </button>
        )}
        {job?.status === 'running' ? (
          <button onClick={() => call('job.cancel', { jobId })}>取消{job.label}</button>
        ) : (
          <div className="tx-line">
            <button
              disabled={historical || !rows.some((r) => !r.width)}
              onClick={() => batch(true)}
            >
              读取结果尺寸 ({rows.filter((r) => !r.width).length})
            </button>
            <button disabled={historical || !checked.length} onClick={() => batch()}>
              导出原图 ({checked.length})
            </button>
          </div>
        )}
        <button
          disabled={historical || !checked.length || checked.some((row) => row.category !== 'ui')}
          onClick={() => review(checked)}
        >
          逐项替换 UI ({checked.length})
        </button>
      </section>
      <section className="tx-scroll">
        {detail ? (
          <>
            <strong>{detail.name}</strong>
            <p>{detail.target}</p>
            {detail.showingAtlas && detail.atlasRegion ? (
              <svg
                className="tx-preview"
                role="img"
                aria-label="图集中的选中区域"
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
              <img className="tx-preview" alt={detail.name} src={detail.preview} />
            )}
            {detail.regionError && (
              <div role="alert">
                <p>无法自动还原子图：{detail.regionError}。确认区域后才可绑定。</p>
                {!historical && (
                  <AtlasRegion
                    id={draft.id}
                    frame={{
                      id: String(detail.assetId),
                      name: detail.name,
                      width: detail.textureWidth,
                      height: detail.textureHeight,
                      source: '',
                    }}
                    sheet={{ preview: detail.preview, width: detail.width, height: detail.height }}
                    apply={(region) => void open(detail, false, region)}
                  />
                )}
              </div>
            )}
            <p>
              Texture2D {detail.textureWidth} × {detail.textureHeight}　
              {detail.rect && `Sprite (${detail.rect})`}
              <br />
              非透明区域 {detail.alpha?.join(', ') || '—'}　边框 {detail.border || '—'}
              {detail.atlasRegion && (
                <small>
                  {detail.atlasRegion.manual ? '手动确认' : '底图区域'}{' '}
                  {detail.atlasRegion.rect.join(', ')}
                  {' · '}偏移 {detail.atlasRegion.offset.join(', ')} · 逆时针{' '}
                  {detail.atlasRegion.rotation}°
                  {detail.atlasRegion.flip === 'horizontal'
                    ? ' · 水平翻转'
                    : detail.atlasRegion.flip === 'vertical'
                      ? ' · 垂直翻转'
                      : ''}
                </small>
              )}
            </p>
            <div className="tx-line">
              {!historical && ['character', 'weapon'].includes(detail.category) && (
                <div>
                  <strong>官方材质引用</strong>
                  {!slots.length ? (
                    <p>未定位到本地官方模型，请核对资源与材质槽。</p>
                  ) : (
                    <>
                      <select value={materialFrame} onChange={(e) => choose(e.target.value)}>
                        <option value="">选择已导入的替换素材</option>
                        {draft.rows
                          .filter((r) => !r.error && !r.excluded)
                          .map((r) => (
                            <option key={r.id} value={r.id}>
                              {r.name}
                            </option>
                          ))}
                      </select>
                      {slots.map((s, i) => (
                        <article key={i}>
                          {s.model} · {s.material} / {s.slot}{' '}
                          <button disabled={!materialFrame} onClick={() => exportMaterial(s)}>
                            导出 EFF 副本
                          </button>
                        </article>
                      ))}
                    </>
                  )}
                </div>
              )}
              <button onClick={() => open(detail, true)}>整图</button>
              <button onClick={() => open(detail)}>原图</button>
              <button
                onClick={() => {
                  const values = favorites.includes(star)
                    ? favorites.filter((v) => v !== star)
                    : [...favorites, star];
                  save(values);
                  localStorage.setItem('textures-stars', JSON.stringify(values));
                }}
              >
                {favorites.includes(star) ? '★ 已收藏' : '☆ 收藏'}
              </button>
              {!historical && !detail.regionError && detail.category === 'ui' && (
                <button
                  className="tx-primary"
                  onClick={() => {
                    if (
                      !confirm(
                        '资源范围将影响所有同名、同尺寸且原图属性匹配的位置。只替换一个位置请使用游戏内拾取。确认全部？',
                      )
                    )
                      return;
                    const { name, width, height, target, rect, border, texture } = detail;
                    bind(
                      {
                        id: crypto.randomUUID(),
                        assetId: detail.assetId,
                        version: detail.version,
                        name,
                        width,
                        height,
                        target,
                        rect,
                        border,
                        pivot: detail.pivot,
                        ppu: detail.ppu,
                        texture,
                        textureWidth: detail.textureWidth,
                        textureHeight: detail.textureHeight,
                        type: detail.kind === 'Sprite' ? 'Sprite' : 'RawImage',
                        scope: 'resource',
                        all: 1,
                        frames: [],
                      },
                      detail.showingAtlas ? undefined : detail.preview,
                    );
                  }}
                >
                  新建替换
                </button>
              )}
            </div>
          </>
        ) : (
          <p>选择资源查看原图和实际替换尺寸。</p>
        )}
      </section>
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
  const [rules, accept] = useState<TextureRule[]>([]);
  const [rows, add] = useState<TextureFrame[]>([]);
  const [choice, choose] = useState('');
  const [fit, resize] = useState<NonNullable<TextureFrame['fit']>>('contain');
  const [detail, show] = useState<TextureDetail>();
  const [preview, display] = useState('');
  const target = targets[rules.length];
  const sources = [...draft.rows, ...rows].filter((r) => !r.error && !r.excluded);
  const frame = sources.find((r) => r.id === choice);
  useEffect(() => {
    let live = true;
    if (target)
      void call('textures.detail', { assetId: target.assetId, version: target.version })
        .then((d) => {
          if (live) show(d);
        })
        .catch((e) => {
          if (live) fail(String(e));
        });
    return () => {
      live = false;
    };
  }, [target]);
  useEffect(() => {
    let live = true;
    if (frame && detail)
      void call('textures.preview', {
        id: draft.id,
        frame: { ...frame, fit },
        size: [detail.width, detail.height],
      })
        .then((src) => {
          if (live) display(src);
        })
        .catch((e) => {
          if (live) fail(String(e));
        });
    return () => {
      live = false;
    };
  }, [frame, fit, detail]);
  async function importRows() {
    try {
      const result = await call('app.pickFile', { multiple: true });
      if (!result.path) return;
      const paths = 'paths' in result && Array.isArray(result.paths) ? result.paths : [result.path];
      const incoming = await call('textures.sources', { id: draft.id, paths });
      add((old) => [...old, ...incoming]);
      fail(
        incoming
          .filter((r) => r.error)
          .map((r) => `${r.name}: ${r.error}`)
          .join(' · '),
      );
    } catch (e) {
      fail(String(e));
    }
  }
  function approve() {
    if (!detail || !frame || !preview) return;
    const { assetId, version, name, width, height, target, rect, border, texture, kind } = detail;
    accept([
      ...rules,
      {
        assetId,
        version,
        name,
        width,
        height,
        target,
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
    show(undefined);
    choose('');
    display('');
    resize('contain');
  }
  return (
    <section className="tx-scroll" style={{ gridColumn: '1 / -1' }}>
      <div className="tx-line">
        <strong>
          批量替换 · 已确认 {rules.length} / {targets.length}
        </strong>
        <button onClick={cancel}>取消并返回</button>
      </div>
      {target ? (
        <>
          <p>
            {target.name} · {target.target}
          </p>
          <div className="tx-line">
            <button onClick={importRows}>导入多张素材</button>
            <select
              value={choice}
              onChange={(e) => {
                choose(e.target.value);
                display('');
              }}
            >
              <option value="">为此目标选择素材</option>
              {sources.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name} · {r.width} × {r.height}
                </option>
              ))}
            </select>
            <select
              value={fit}
              onChange={(e) => {
                resize(e.target.value as typeof fit);
                display('');
              }}
            >
              <option value="contain">透明补边</option>
              <option value="crop">等比裁切</option>
              <option value="stretch">拉伸</option>
            </select>
          </div>
          <div className="tx-pair">
            {detail && <img className="tx-preview" src={detail.preview} alt="原图" />}
            {preview && <img className="tx-preview" src={preview} alt="替换预览" />}
          </div>
          <button disabled={!preview} onClick={approve}>
            确认替换该资源所有匹配位置
          </button>
        </>
      ) : (
        <button
          className="tx-primary"
          onClick={() =>
            append(
              rules,
              rows.filter((row) => rules.some((r) => r.frames[0].id === row.id)),
            )
          }
        >
          将全部替换加入草稿
        </button>
      )}
      {rules.map((r) => (
        <p key={r.id}>
          {r.name} ← {r.frames[0].name} · {r.width} × {r.height}
        </p>
      ))}
    </section>
  );
}
