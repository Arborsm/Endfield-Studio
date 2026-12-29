import { AtlasRegion, TargetPreview } from './AtlasRegion';
import { useEffect, useRef, useState } from 'react';
import { PreviewPlayer } from './previewPlayer';
import { call } from '../../rpc/client';
import type { TextureDraft, TextureFrame, TextureRule } from '../../rpc/schema';

function Frame({
  id,
  frame,
  rule,
  small = false,
  scale = 1,
  vertical = 1,
}: {
  id: string;
  frame: TextureFrame;
  rule: TextureRule;
  small?: boolean;
  scale?: number;
  vertical?: number;
}) {
  const [src, set] = useState('');
  useEffect(() => {
    let live = true;
    set('');
    if (!frame.original)
      void call('textures.preview', {
        id,
        frame,
        size: [rule.width, rule.height],
        border: rule.border,
        controlSize:
          scale !== 1 || vertical !== 1
            ? [Math.round(rule.width * scale), Math.round(rule.height * vertical)]
            : undefined,
        limit: small ? 80 : 720,
      })
        .then((v) => {
          if (live) set(v);
        })
        .catch(() => {
          if (live) set('error');
        });
    return () => {
      live = false;
    };
  }, [id, frame, rule.width, rule.height, rule.border, scale, vertical, small]);
  return frame.original ? (
    '使用原图'
  ) : src === 'error' ? (
    '读取失败'
  ) : src ? (
    small ? (
      <img src={src} alt={frame.name} />
    ) : (
      <TargetPreview rule={rule} src={src} alt={frame.name} />
    )
  ) : null;
}
export function Timeline({
  draft,
  rule,
  original,
  patch,
}: {
  draft: TextureDraft;
  rule: TextureRule;
  original?: string;
  patch: (p: Partial<TextureRule>) => void;
}) {
  const [index, select] = useState(0);
  const [play, start] = useState(false);
  const [scale, resize] = useState(1);
  const [vertical, resizeHeight] = useState(1);
  const columns = rule.group ? draft.rules.filter((c) => c.group === rule.group) : [rule];
  const master = columns.find((c) => c.master) || rule;
  const mode = master.playback || 'on_enter';
  const count = Math.max(...columns.map((c) => c.frames.length));
  const { frames } = rule;
  const i = Math.min(index, Math.max(0, frames.length - 1));
  const current = frames[i];
  const [resolved, resolve] = useState<{ id?: string; original?: boolean; error?: string }>({});
  const fixed = rule.variant === 'conditions' || rule.variant === 'fixed';
  useEffect(() => {
    let live = true;
    resolve({});
    if (!fixed) return;
    const timer = setTimeout(() => {
      void call('textures.variant', { rule })
        .then((result) => {
          if (live) resolve(result);
        })
        .catch((error) => {
          if (live) resolve({ error: String(error) });
        });
    }, 150);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [rule, fixed]);
  const chosen = frames.find((frame) => frame.id === resolved.id);
  const player = useRef<PreviewPlayer | null>(null);
  const [loaded, stage] = useState<string[] | null>(null);
  const [loading, wait] = useState(false);
  const [exhausted, stop] = useState(false);
  const [visible, visibility] = useState(!document.hidden);
  const [choice, choose] = useState('');
  const source = draft.rows.find((r) => r.id === choice);
  const interval = Math.max(1, Math.min(3600, master.interval_seconds || 10)) * 1000;
  const remaining = useRef(interval);
  const incomplete =
    columns.some((c) => c.frames.length !== count) ||
    (!!rule.group && columns.filter((c) => c.master).length !== 1);
  function reset() {
    player.current = null;
    stage(null);
    wait(false);
    start(false);
    stop(false);
    remaining.current = interval;
  }
  useEffect(() => {
    reset();
    return () => {
      player.current = null;
    };
  }, [draft.rules, scale, vertical]);
  useEffect(() => {
    const toggle = () => visibility(!document.hidden);
    document.addEventListener('visibilitychange', toggle);
    return () => document.removeEventListener('visibilitychange', toggle);
  }, []);
  function jump(row: number) {
    reset();
    select(row);
  }
  async function advance(previous = false, first = false) {
    if (loading || incomplete || !count) return;
    const cursor = player.current ?? new PreviewPlayer(count, master.order === 'shuffle');
    if (!player.current && !first) cursor.current = i;
    player.current = cursor;
    wait(true);
    let pictures: string[] = [];
    const row = await cursor.advance(async (j) => {
      if (player.current !== cursor) throw new Error('已取消');
      pictures = await Promise.all(
        columns.map(async (column) => {
          const frame = column.frames[j];
          if (frame.original) return '';
          try {
            return await call('textures.preview', {
              id: draft.id,
              frame,
              size: [column.width, column.height],
              border: column.border,
              controlSize:
                column === rule && (scale !== 1 || vertical !== 1)
                  ? [Math.round(column.width * scale), Math.round(column.height * vertical)]
                  : undefined,
              limit: column === rule ? 720 : 160,
            });
          } catch (e) {
            throw new Error(`${column.name} / ${frame.name}: ${String(e)}`);
          }
        }),
      );
    }, previous);
    if (player.current !== cursor) return;
    wait(false);
    remaining.current = interval;
    if (row < 0 || cursor.failures.size === count) {
      stop(true);
      start(false);
      stage(null);
      return;
    }
    if (pictures.length) {
      select(row);
      stage(pictures);
    }
    if (count - cursor.failures.size < 2) start(false);
  }
  useEffect(() => {
    if (mode !== 'interval' || !play || loading || !visible || count < 2 || !loaded) return;
    const began = performance.now();
    let fired = false;
    const timer = setTimeout(() => {
      fired = true;
      void advance();
    }, remaining.current);
    return () => {
      clearTimeout(timer);
      if (!fired) remaining.current = Math.max(0, remaining.current - (performance.now() - began));
    };
  }, [play, loading, visible, count, loaded, mode]);
  const update = (items: TextureFrame[]) => {
    const same = items.findIndex((f) => f.id === current?.id);
    select(same >= 0 ? same : i < items.length ? i : 0);
    const manual = items.some((frame) => frame.condition) && !rule.variant;
    patch({ frames: items, ...(manual ? { variant: 'manual', playback: 'manual' } : {}) });
  };
  const replace = (p: Partial<TextureFrame>) =>
    update(frames.map((f, j) => (i === j ? { ...f, ...p } : f)));
  return (
    <>
      <div className="tx-line">
        <strong>
          {rule.name} · {rule.width} × {rule.height}
        </strong>
        <span>{rule.scope === 'control' ? `${rule.page} / ${rule.control}` : '所有匹配位置'}</span>
        <label title="包优先级和作用范围相同时，数字大的绑定优先">
          同级排序{' '}
          <input
            type="number"
            value={rule.rank ?? 0}
            onChange={(e) => patch({ rank: Number(e.target.value) })}
          />
        </label>
      </div>
      {rule.border?.split(',').some((v) => Number(v) > 0) && (
        <div className="tx-line">
          <label>
            九宫格 · 控件宽度 {Math.round(rule.width * scale)} px
            <input
              type="range"
              min={1}
              max={3}
              step={0.1}
              value={scale}
              onChange={(e) => resize(Number(e.target.value))}
            />
          </label>
          <label>
            控件高度 {Math.round(rule.height * vertical)} px
            <input
              type="range"
              min={1}
              max={3}
              step={0.1}
              value={vertical}
              onChange={(e) => resizeHeight(Number(e.target.value))}
            />
          </label>
          <small>边框（左、下、右、上）{rule.border}</small>
        </div>
      )}
      {rule.uv && <p>RawImage 可见 UV (x, y, w, h)：{rule.uv} · 标框仅显示与底图相交的部分</p>}
      <div className="tx-pair">
        {original && <TargetPreview rule={rule} src={original} alt="原图" />}
        {exhausted ? (
          <p>没有有效方案，恢复原图</p>
        ) : loaded && current ? (
          loaded[columns.indexOf(rule)] ? (
            <TargetPreview rule={rule} src={loaded[columns.indexOf(rule)]} alt={current.name} />
          ) : (
            <span>使用原图</span>
          )
        ) : current ? (
          <Frame id={draft.id} frame={current} rule={rule} scale={scale} vertical={vertical} />
        ) : (
          <p>拖入图片或从工作单添加素材</p>
        )}
      </div>
      <div className="tx-line">
        {current && (
          <>
            <select
              value={current.fit || 'contain'}
              onChange={(e) => replace({ fit: e.target.value as TextureFrame['fit'] })}
            >
              <option value="contain">完整显示 · 透明补边</option>
              <option value="crop">等比裁切</option>
              <option value="stretch">拉伸</option>
            </select>
            {!current.original && (
              <AtlasRegion
                key={current.id}
                id={draft.id}
                frame={current}
                apply={(region) => replace({ region })}
              />
            )}
            <button
              onClick={() => {
                const items = [...frames];
                items.splice(i + 1, 0, {
                  ...current,
                  rowId: current.rowId || current.id,
                  id: crypto.randomUUID(),
                });
                update(items);
              }}
            >
              复制
            </button>
            <button onClick={() => update(frames.filter((_, j) => j !== i))}>移除</button>
            <button onClick={() => update([])}>清空</button>
          </>
        )}
      </div>
      <div className="tx-line">
        <select aria-label="选择素材" value={choice} onChange={(e) => choose(e.target.value)}>
          <option value="">选择素材</option>
          {draft.rows
            .filter((f) => !f.error && !f.excluded)
            .map((f) => (
              <option key={f.id} value={f.id}>
                {f.name}
              </option>
            ))}
        </select>
        <button
          disabled={!source}
          onClick={() => {
            if (!source) return;
            const items = [...frames];
            items.splice(
              i,
              0,
              frames.some((f) => f.id === source.id)
                ? { ...source, rowId: source.id, id: crypto.randomUUID() }
                : source,
            );
            update(items);
          }}
        >
          插入
        </button>
        <button
          disabled={!source || !current}
          onClick={() => {
            if (source)
              update(
                frames.map((f, j) =>
                  j === i ? { ...source, rowId: source.id, id: current.id } : f,
                ),
              );
          }}
        >
          替换当前项
        </button>
      </div>
      {(frames.some((f) => f.condition) || fixed) && current && (
        <div className="tx-line">
          <button
            aria-pressed={rule.variant === 'manual'}
            onClick={() => patch({ variant: 'manual', playback: 'manual' })}
          >
            保留为手动方案
          </button>
          <button
            aria-pressed={rule.variant === 'fixed'}
            disabled={!!rule.group}
            onClick={() => patch({ variant: 'fixed', fallback: current.id })}
          >
            固定当前项
          </button>
          <button
            aria-pressed={rule.variant === 'carousel'}
            onClick={() => patch({ variant: 'carousel', playback: 'on_enter' })}
          >
            合并轮播
          </button>
          <button
            aria-pressed={rule.variant === 'conditions'}
            disabled={
              !!rule.group ||
              frames.some(
                (f) => !f.condition || f.variables?.some((v) => f.defaults?.[v] === undefined),
              )
            }
            onClick={() =>
              patch({
                variant: 'conditions',
                values: Object.assign({}, ...frames.map((f) => f.defaults)),
                fallback: current.id,
              })
            }
          >
            按变量导出
          </button>
          {rule.variant === 'conditions' && (
            <>
              {Object.entries(rule.values || {}).map(([name, value]) => (
                <label key={name}>
                  {name}
                  <input
                    type="number"
                    value={value}
                    onChange={(e) =>
                      patch({ values: { ...rule.values, [name]: Number(e.target.value) } })
                    }
                  />
                </label>
              ))}
              <label>
                未命中时
                <select value={rule.fallback} onChange={(e) => patch({ fallback: e.target.value })}>
                  <option value="@original">使用原图</option>
                  {frames.map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.name}
                    </option>
                  ))}
                </select>
              </label>
              <small>按源分支顺序选取第一张匹配图，导出为固定图。</small>
            </>
          )}
          {fixed && (
            <div role="status">
              {resolved.error ||
                (resolved.original ? (
                  '导出结果 · 使用原图'
                ) : chosen ? (
                  <>
                    导出结果 · {chosen.name}{' '}
                    <button onClick={() => jump(frames.indexOf(chosen))}>定位选中方案</button>
                  </>
                ) : (
                  '正在检查方案…'
                ))}
            </div>
          )}
        </div>
      )}
      <div className="tx-strip">
        {frames.map((f, j) => (
          <button
            key={f.id}
            aria-pressed={i === j}
            draggable
            onDragStart={(e) => e.dataTransfer.setData('text/plain', f.id)}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              const from = frames.findIndex((v) => v.id === e.dataTransfer.getData('text/plain'));
              if (from < 0) return;
              const items = [...frames];
              items.splice(j, 0, ...items.splice(from, 1));
              update(items);
            }}
            onClick={() => jump(j)}
            title={f.name}
          >
            <Frame small id={draft.id} rule={rule} frame={f} />
            <small>
              {j + 1}. {f.name}
            </small>
          </button>
        ))}
      </div>
      <div className="tx-line">
        <select
          disabled={rule !== master || fixed || rule.variant === 'manual'}
          value={mode}
          onChange={(e) => patch({ playback: e.target.value })}
        >
          <option value="on_enter">进入页面</option>
          <option value="interval">可见时定时</option>
          <option value="manual">手动</option>
        </select>
        <select
          disabled={rule !== master}
          value={master.order || 'sequential'}
          onChange={(e) => patch({ order: e.target.value })}
        >
          <option value="sequential">顺序循环</option>
          <option value="shuffle">随机洗牌</option>
        </select>
        <label>
          秒{' '}
          <input
            type="number"
            min={1}
            max={3600}
            disabled={rule !== master || mode !== 'interval'}
            value={master.interval_seconds ?? 10}
            onChange={(e) => patch({ interval_seconds: Number(e.target.value) })}
          />
        </label>
        <button
          disabled={
            fixed ||
            !count ||
            incomplete ||
            loading ||
            (!!loaded && count - (player.current?.failures.size ?? 0) === 1)
          }
          onClick={() => {
            if (exhausted) {
              reset();
              return;
            }
            if (!play && !player.current) void advance(false, true);
            start(!play);
          }}
        >
          {exhausted ? '重置试播' : play ? '暂停' : '试播'}
        </button>
        {mode === 'on_enter' && (
          <button disabled={!play || loading || exhausted} onClick={() => advance()}>
            模拟再次进入
          </button>
        )}
        {master !== rule && <small>播放设置跟随主目标 {master.name}</small>}
        <button
          disabled={
            incomplete ||
            loading ||
            exhausted ||
            !(player.current?.canGoBack ?? (master.order !== 'shuffle' && count > 1))
          }
          onClick={() => advance(true)}
        >
          上一张
        </button>
        <button disabled={!current || incomplete || loading || exhausted} onClick={() => advance()}>
          下一张
        </button>
        {incomplete && <small>请选择唯一主目标并补齐同步行后试播。</small>}
        {loading && <small>正在准备整行…</small>}
        {player.current && (
          <small>
            可用 {count - player.current.failures.size} / {count}
          </small>
        )}
        {Array.from(player.current?.failures ?? []).map(([row, reason]) => (
          <small key={row}>
            已跳过第 {row + 1} 行 · {reason}
          </small>
        ))}
      </div>
      <div className="tx-line">
        <input
          placeholder="同步组 ID"
          value={rule.group || ''}
          onChange={(e) => patch({ group: e.target.value })}
        />
        {rule.group && (
          <>
            <label>
              <input
                type="checkbox"
                checked={!!rule.master}
                onChange={(e) => patch({ master: Number(e.target.checked) })}
              />
              主目标
            </label>
            <button
              onClick={() =>
                update([
                  ...frames,
                  {
                    id: crypto.randomUUID(),
                    name: '原图',
                    source: '',
                    original: true,
                    width: rule.width,
                    height: rule.height,
                  },
                ])
              }
            >
              添加原图行
            </button>
          </>
        )}
      </div>
      {rule.group && (
        <>
          <button
            disabled={!current || !count}
            onClick={() =>
              update(
                Array.from({ length: count }, (_, j) => ({
                  ...current,
                  rowId: current.rowId || current.id,
                  id: j === i ? current.id : crypto.randomUUID(),
                })),
              )
            }
          >
            固定当前图到整列
          </button>
          <table>
            <thead>
              <tr>
                <th>方案</th>
                {columns.map((c) => (
                  <th key={c.id}>
                    {c.master ? '★ ' : ''}
                    {c.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {Array.from({ length: count }, (_, row) => (
                <tr key={row}>
                  <td>
                    <button aria-pressed={i === row} onClick={() => jump(row)}>
                      {row + 1}
                    </button>
                  </td>
                  {columns.map((c) => (
                    <td key={c.id}>{c.frames[row]?.name || '缺图'}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          <div className="tx-pair">
            {columns.map((c, j) =>
              exhausted ? null : loaded ? (
                loaded[j] ? (
                  <img key={c.id} src={loaded[j]} alt={c.name} />
                ) : (
                  <span key={c.id}>使用原图</span>
                )
              ) : (
                c.frames[i] && <Frame small key={c.id} id={draft.id} frame={c.frames[i]} rule={c} />
              ),
            )}
          </div>
        </>
      )}
    </>
  );
}
