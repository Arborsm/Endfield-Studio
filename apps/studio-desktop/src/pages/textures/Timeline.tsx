/** Rule preview stage, filmstrip frame editor, variant selector, playback deck, and sync group table. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input, Spinner, Switch, Text } from '@fluentui/react-components';
import {
  CopyIcon,
  ImageIcon,
  PauseIcon,
  PlayIcon,
  PlusIcon,
  RotateCcwIcon,
  SkipNextIcon,
  SkipPrevIcon,
  TrashIcon,
} from '../../components/Icons';
import { StatusPill, StudioCard, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { TextureDraft, TextureFrame, TextureRule } from '../../rpc/schema';
import { AtlasRegion, TargetPreview } from './AtlasRegion';
import { PreviewPlayer } from './previewPlayer';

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
  const { t } = useTranslation();
  const [src, setSrc] = useState('');
  useEffect(() => {
    let live = true;
    setSrc('');
    if (!frame.original) {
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
          if (live) setSrc(v);
        })
        .catch(() => {
          if (live) setSrc('error');
        });
    }
    return () => {
      live = false;
    };
  }, [id, frame, rule.width, rule.height, rule.border, scale, vertical, small]);

  if (frame.original) {
    return <StatusPill tone="neutral">{t('textures.useOriginal', '使用原图')}</StatusPill>;
  }
  if (src === 'error') {
    return <StatusPill tone="error">{t('textures.timeline.readFailed', '读取失败')}</StatusPill>;
  }
  if (!src) {
    return <Spinner size={small ? 'extra-small' : 'small'} />;
  }
  return small ? (
    <img src={src} alt={frame.name} />
  ) : (
    <TargetPreview rule={rule} src={src} alt={frame.name} />
  );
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
  const { t } = useTranslation();
  const [index, setIndex] = useState(0);
  const [play, setPlay] = useState(false);
  const [scale, setScale] = useState(1);
  const [vertical, setVertical] = useState(1);
  const [dropTargetIdx, setDropTargetIdx] = useState<number | null>(null);

  const columns = rule.group ? draft.rules.filter((c) => c.group === rule.group) : [rule];
  const master = columns.find((c) => c.master) || rule;
  const mode = master.playback || 'on_enter';
  const count = Math.max(...columns.map((c) => c.frames.length), 0);
  const { frames } = rule;
  const i = Math.min(index, Math.max(0, frames.length - 1));
  const current = frames[i];

  const [resolved, setResolved] = useState<{ id?: string; original?: boolean; error?: string }>({});
  const fixed = rule.variant === 'conditions' || rule.variant === 'fixed';

  useEffect(() => {
    let live = true;
    setResolved({});
    if (!fixed) return;
    const timer = setTimeout(() => {
      void call('textures.variant', { rule })
        .then((result) => {
          if (live) setResolved(result);
        })
        .catch((error) => {
          if (live) setResolved({ error: String(error) });
        });
    }, 150);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [rule, fixed]);

  const chosen = frames.find((frame) => frame.id === resolved.id);
  const player = useRef<PreviewPlayer | null>(null);
  const [loaded, setLoaded] = useState<string[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [exhausted, setExhausted] = useState(false);
  const [visible, setVisible] = useState(!document.hidden);
  const [choice, setChoice] = useState('');
  const source = draft.rows.find((r) => r.id === choice);
  const interval = Math.max(1, Math.min(3600, master.interval_seconds || 10)) * 1000;
  const remaining = useRef(interval);
  const incomplete =
    columns.some((c) => c.frames.length !== count) ||
    (!!rule.group && columns.filter((c) => c.master).length !== 1);

  const existingGroups = useMemo(
    () => Array.from(new Set(draft.rules.map((r) => r.group).filter(Boolean) as string[])),
    [draft.rules],
  );

  function reset() {
    player.current = null;
    setLoaded(null);
    setLoading(false);
    setPlay(false);
    setExhausted(false);
    remaining.current = interval;
  }

  useEffect(() => {
    reset();
    return () => {
      player.current = null;
    };
  }, [draft.rules, scale, vertical]);

  useEffect(() => {
    const toggle = () => setVisible(!document.hidden);
    document.addEventListener('visibilitychange', toggle);
    return () => document.removeEventListener('visibilitychange', toggle);
  }, []);

  function jump(row: number) {
    reset();
    setIndex(row);
  }

  async function advance(previous = false, first = false) {
    if (loading || incomplete || !count) return;
    const cursor = player.current ?? new PreviewPlayer(count, master.order === 'shuffle');
    if (!player.current && !first) cursor.current = i;
    player.current = cursor;
    setLoading(true);
    let pictures: string[] = [];
    const row = await cursor.advance(async (j) => {
      if (player.current !== cursor) throw new Error(t('common.cancelled', '已取消'));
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
    setLoading(false);
    remaining.current = interval;
    if (row < 0 || cursor.failures.size === count) {
      setExhausted(true);
      setPlay(false);
      setLoaded(null);
      return;
    }
    if (pictures.length) {
      setIndex(row);
      setLoaded(pictures);
    }
    if (count - cursor.failures.size < 2) setPlay(false);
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

  const updateFrames = (items: TextureFrame[]) => {
    const same = items.findIndex((f) => f.id === current?.id);
    setIndex(same >= 0 ? same : i < items.length ? i : 0);
    const manual = items.some((frame) => frame.condition) && !rule.variant;
    patch({ frames: items, ...(manual ? { variant: 'manual', playback: 'manual' } : {}) });
  };

  const replaceCurrentFrame = (p: Partial<TextureFrame>) =>
    updateFrames(frames.map((f, j) => (i === j ? { ...f, ...p } : f)));

  const assetOptions = useMemo(
    () => [
      { value: '', label: t('textures.timeline.pickAsset', '从素材库选择…') },
      ...draft.rows
        .filter((f) => !f.error && !f.excluded)
        .map((f) => ({ value: f.id, label: `${f.name} (${f.width}×${f.height})` })),
    ],
    [draft.rows, t],
  );

  const playbackOptions = useMemo(
    () => [
      { value: 'on_enter', label: t('textures.playback.onEnter', '进入页面切换') },
      { value: 'interval', label: t('textures.playback.interval', '可见时定时轮播') },
      { value: 'manual', label: t('textures.playback.manual', '手动切换') },
    ],
    [t],
  );

  const orderOptions = useMemo(
    () => [
      { value: 'sequential', label: t('textures.order.sequential', '顺序循环') },
      { value: 'shuffle', label: t('textures.order.shuffle', '随机洗牌') },
    ],
    [t],
  );

  const fallbackOptions = useMemo(
    () => [
      { value: '@original', label: t('textures.useOriginal', '使用原图') },
      ...frames.map((f) => ({ value: f.id, label: f.name })),
    ],
    [frames, t],
  );

  const hasNineSlice = Boolean(rule.border?.split(',').some((v) => Number(v) > 0));
  const currentFit = current?.fit || 'contain';

  return (
    <div className="tx-stack">
      {/* Target Header */}
      <div className="tx-row-between">
        <div className="tx-row" style={{ gap: 7 }}>
          <Text weight="semibold" size={300}>
            {rule.name}
          </Text>
          <StatusPill tone="neutral">
            {rule.width} × {rule.height}
          </StatusPill>
          <StatusPill tone={rule.scope === 'control' ? 'info' : 'warning'}>
            {rule.scope === 'control'
              ? `${rule.page ? `${rule.page} / ` : ''}${rule.control || ''}`
              : t('textures.scopeAll', '所有匹配位置')}
          </StatusPill>
        </div>
        <label
          className="tx-row"
          style={{ gap: 6 }}
          title={t(
            'textures.timeline.rankTip',
            '包优先级和作用范围相同时，同级排序数字更大的绑定优先生效',
          )}
        >
          <span className="tx-field-label">{t('textures.timeline.rank', '同级排序')}</span>
          <input
            type="number"
            className="tx-num-input"
            value={rule.rank ?? 0}
            onChange={(e) => patch({ rank: Number(e.target.value) })}
          />
        </label>
      </div>

      {/* 9-Slice Test Controls */}
      {hasNineSlice ? (
        <div className="tx-subcard">
          <div className="tx-row-between">
            <div className="tx-row" style={{ gap: 14 }}>
              <label className="tx-row" style={{ gap: 6 }}>
                <span className="tx-field-label tx-tabular">
                  {t('textures.timeline.sliceWidth', '九宫格宽 {{px}}px', {
                    px: Math.round(rule.width * scale),
                  })}
                </span>
                <input
                  type="range"
                  className="wf-range"
                  style={{ width: 96 }}
                  min={1}
                  max={3}
                  step={0.1}
                  value={scale}
                  onChange={(e) => setScale(Number(e.target.value))}
                />
              </label>
              <label className="tx-row" style={{ gap: 6 }}>
                <span className="tx-field-label tx-tabular">
                  {t('textures.timeline.sliceHeight', '高 {{px}}px', {
                    px: Math.round(rule.height * vertical),
                  })}
                </span>
                <input
                  type="range"
                  className="wf-range"
                  style={{ width: 96 }}
                  min={1}
                  max={3}
                  step={0.1}
                  value={vertical}
                  onChange={(e) => setVertical(Number(e.target.value))}
                />
              </label>
            </div>
            <div className="tx-row" style={{ gap: 6 }}>
              <span className="tx-muted tx-mono">
                {t('textures.borderShort', '边框')} {rule.border}
              </span>
              {scale !== 1 || vertical !== 1 ? (
                <Button
                  size="small"
                  appearance="subtle"
                  icon={<RotateCcwIcon size={12} />}
                  onClick={() => {
                    setScale(1);
                    setVertical(1);
                  }}
                >
                  1×
                </Button>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}

      {rule.uv ? (
        <div className="tx-muted tx-mono">
          {t(
            'textures.timeline.uvNote',
            'RawImage 可见 UV (x, y, w, h)：{{uv}} · 标框仅显示与底图相交区域',
            { uv: rule.uv },
          )}
        </div>
      ) : null}

      {/* Side-by-Side Comparison Stage */}
      <div className="tx-preview-pair">
        {original ? (
          <div className="tx-stage-card">
            <div className="tx-stage-label">
              <span>{t('textures.originalRef', '原图参考')}</span>
              <span className="tx-tabular">
                {rule.width} × {rule.height}
              </span>
            </div>
            <div className="tx-stage-viewport tx-checker">
              <TargetPreview rule={rule} src={original} alt={t('textures.originalRef', '原图参考')} />
            </div>
          </div>
        ) : null}

        <div className="tx-stage-card">
          <div className="tx-stage-label">
            <span>{t('textures.replacementPreview', '替换预览')}</span>
            {current ? (
              <span className="tx-ellipsis tx-tabular">
                #{i + 1}/{frames.length} · {current.name}
              </span>
            ) : null}
          </div>
          <div className="tx-stage-viewport tx-checker">
            {exhausted ? (
              <StatusPill tone="warning">
                {t('textures.timeline.exhausted', '没有有效方案，已恢复原图')}
              </StatusPill>
            ) : loaded && current ? (
              loaded[columns.indexOf(rule)] ? (
                <TargetPreview
                  rule={rule}
                  src={loaded[columns.indexOf(rule)]}
                  alt={current.name}
                />
              ) : (
                <StatusPill tone="neutral">{t('textures.useOriginal', '使用原图')}</StatusPill>
              )
            ) : current ? (
              <Frame id={draft.id} frame={current} rule={rule} scale={scale} vertical={vertical} />
            ) : (
              <div className="tx-empty-state" style={{ minHeight: 0, padding: 14 }}>
                <ImageIcon size={20} />
                <Text size={200} className="tx-muted">
                  {t('textures.timeline.dropHint', '拖入图片，或从右侧素材列表添加到此目标')}
                </Text>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Selected Frame Controls & Asset Insertion */}
      <div className="tx-subcard">
        {current ? (
          <div className="tx-row-between">
            <div className="tx-row" style={{ gap: 6 }}>
              <div className="studio-seg-group" role="group" aria-label={t('textures.mapping.fitPolicy', '尺寸策略')}>
                {(
                  [
                    ['contain', t('textures.fit.containShort', '等比留边')],
                    ['crop', t('textures.fit.crop', '等比裁切')],
                    ['stretch', t('textures.fit.stretch', '拉伸')],
                  ] as const
                ).map(([fitVal, label]) => (
                  <button
                    key={fitVal}
                    type="button"
                    className={
                      currentFit === fitVal ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'
                    }
                    onClick={() => replaceCurrentFrame({ fit: fitVal })}
                  >
                    {label}
                  </button>
                ))}
              </div>
              {!current.original ? (
                <AtlasRegion
                  key={current.id}
                  id={draft.id}
                  frame={current}
                  apply={(region) => replaceCurrentFrame({ region })}
                />
              ) : null}
            </div>
            <div className="tx-row" style={{ gap: 5 }}>
              <Button
                size="small"
                appearance="subtle"
                icon={<CopyIcon size={12} />}
                onClick={() => {
                  const items = [...frames];
                  items.splice(i + 1, 0, {
                    ...current,
                    rowId: current.rowId || current.id,
                    id: crypto.randomUUID(),
                  });
                  updateFrames(items);
                }}
              >
                {t('textures.timeline.duplicate', '复制')}
              </Button>
              <Button
                size="small"
                appearance="subtle"
                icon={<TrashIcon size={12} />}
                onClick={() => updateFrames(frames.filter((_, j) => j !== i))}
              >
                {t('textures.timeline.remove', '移除')}
              </Button>
              <Button
                size="small"
                appearance="subtle"
                onClick={() => updateFrames([])}
              >
                {t('textures.timeline.clearAll', '清空')}
              </Button>
            </div>
          </div>
        ) : null}

        <div className="tx-row">
          <div style={{ flex: '1 1 180px', minWidth: 140 }}>
            <StudioSelect
              ariaLabel={t('textures.timeline.pickAsset', '选择素材')}
              value={choice}
              options={assetOptions}
              onChange={setChoice}
            />
          </div>
          <Button
            size="small"
            icon={<PlusIcon size={12} />}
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
              updateFrames(items);
            }}
          >
            {t('textures.timeline.insert', '插入')}
          </Button>
          <Button
            size="small"
            disabled={!source || !current}
            onClick={() => {
              if (source && current) {
                updateFrames(
                  frames.map((f, j) =>
                    j === i ? { ...source, rowId: source.id, id: current.id } : f,
                  ),
                );
              }
            }}
          >
            {t('textures.timeline.replaceCurrent', '替换当前项')}
          </Button>
        </div>

        {/* Filmstrip */}
        {frames.length > 0 ? (
          <div className="tx-strip">
            {frames.map((f, j) => (
              <button
                key={f.id}
                type="button"
                className="tx-strip-card"
                aria-pressed={i === j}
                data-drop-over={dropTargetIdx === j ? '1' : undefined}
                draggable
                onDragStart={(e) => e.dataTransfer.setData('text/plain', f.id)}
                onDragOver={(e) => {
                  e.preventDefault();
                  if (dropTargetIdx !== j) setDropTargetIdx(j);
                }}
                onDragLeave={() => setDropTargetIdx((cur) => (cur === j ? null : cur))}
                onDrop={(e) => {
                  setDropTargetIdx(null);
                  const from = frames.findIndex((v) => v.id === e.dataTransfer.getData('text/plain'));
                  if (from < 0 || from === j) return;
                  const items = [...frames];
                  items.splice(j, 0, ...items.splice(from, 1));
                  updateFrames(items);
                }}
                onDragEnd={() => setDropTargetIdx(null)}
                onClick={() => jump(j)}
                title={`${j + 1}. ${f.name}`}
              >
                <div className="tx-strip-thumb tx-checker">
                  <Frame small id={draft.id} rule={rule} frame={f} />
                </div>
                <span className="tx-strip-name">
                  {j + 1}. {f.name}
                </span>
              </button>
            ))}
          </div>
        ) : null}
      </div>

      {/* Conditional / Variant Mode Card */}
      {(frames.some((f) => f.condition) || fixed) && current ? (
        <div className="tx-subcard">
          <div className="tx-row-between">
            <Text weight="semibold" size={200}>
              {t('textures.variant.heading', '多变体导出策略')}
            </Text>
            <div className="studio-seg-group">
              <button
                type="button"
                className={
                  rule.variant === 'manual' ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'
                }
                onClick={() => patch({ variant: 'manual', playback: 'manual' })}
              >
                {t('textures.variant.manual', '手动方案')}
              </button>
              <button
                type="button"
                disabled={!!rule.group}
                className={
                  rule.variant === 'fixed' ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'
                }
                onClick={() => patch({ variant: 'fixed', fallback: current.id })}
              >
                {t('textures.variant.fixed', '固定当前项')}
              </button>
              <button
                type="button"
                className={
                  rule.variant === 'carousel'
                    ? 'studio-seg-btn studio-seg-btn-active'
                    : 'studio-seg-btn'
                }
                onClick={() => patch({ variant: 'carousel', playback: 'on_enter' })}
              >
                {t('textures.variant.carousel', '合并轮播')}
              </button>
              <button
                type="button"
                disabled={
                  !!rule.group ||
                  frames.some(
                    (f) => !f.condition || f.variables?.some((v) => f.defaults?.[v] === undefined),
                  )
                }
                className={
                  rule.variant === 'conditions'
                    ? 'studio-seg-btn studio-seg-btn-active'
                    : 'studio-seg-btn'
                }
                onClick={() =>
                  patch({
                    variant: 'conditions',
                    values: Object.assign({}, ...frames.map((f) => f.defaults)),
                    fallback: current.id,
                  })
                }
              >
                {t('textures.variant.conditions', '按变量导出')}
              </button>
            </div>
          </div>

          {rule.variant === 'conditions' ? (
            <div className="tx-stack-sm">
              <div className="tx-row">
                {Object.entries(rule.values || {}).map(([name, value]) => (
                  <label key={name} className="tx-row" style={{ gap: 5 }}>
                    <span className="tx-mono">{name} =</span>
                    <input
                      type="number"
                      className="tx-num-input"
                      value={value}
                      onChange={(e) =>
                        patch({ values: { ...rule.values, [name]: Number(e.target.value) } })
                      }
                    />
                  </label>
                ))}
                <div className="tx-row" style={{ gap: 6 }}>
                  <span className="tx-field-label">{t('textures.variant.fallback', '未命中时')}</span>
                  <div style={{ width: 150 }}>
                    <StudioSelect
                      ariaLabel={t('textures.variant.fallback', '未命中时')}
                      value={rule.fallback || '@original'}
                      options={fallbackOptions}
                      onChange={(val) => patch({ fallback: val })}
                    />
                  </div>
                </div>
              </div>
              <span className="tx-muted">
                {t(
                  'textures.variant.conditionsHint',
                  '按源分支顺序选取第一张匹配的贴图，导出为固定单图。',
                )}
              </span>
            </div>
          ) : null}

          {fixed ? (
            <div className="tx-row" role="status">
              {resolved.error ? (
                <StatusPill tone="error">{resolved.error}</StatusPill>
              ) : resolved.original ? (
                <StatusPill tone="neutral">
                  {t('textures.variant.resultOriginal', '导出结果 · 使用原图')}
                </StatusPill>
              ) : chosen ? (
                <>
                  <StatusPill tone="success">
                    {t('textures.variant.resultChosen', '导出结果 · {{name}}', {
                      name: chosen.name,
                    })}
                  </StatusPill>
                  <Button
                    size="small"
                    appearance="subtle"
                    onClick={() => jump(frames.indexOf(chosen))}
                  >
                    {t('textures.variant.locateChosen', '定位选中方案')}
                  </Button>
                </>
              ) : (
                <div className="tx-loading-inline">
                  <Spinner size="extra-small" />
                  <Text size={200}>{t('textures.variant.checking', '正在检查方案…')}</Text>
                </div>
              )}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Playback & Rehearsal Deck */}
      <div className="tx-subcard">
        <div className="tx-row-between">
          <Text weight="semibold" size={200}>
            {t('textures.playback.heading', '轮播与试播控制')}
          </Text>
          {master !== rule ? (
            <StatusPill tone="info">
              {t('textures.playback.followsMaster', '跟随主目标 {{name}}', { name: master.name })}
            </StatusPill>
          ) : null}
        </div>

        <div className="tx-row">
          <div style={{ width: 140 }}>
            <StudioSelect
              ariaLabel={t('textures.playback.trigger', '切换时机')}
              disabled={rule !== master || fixed || rule.variant === 'manual'}
              value={mode}
              options={playbackOptions}
              onChange={(val) => patch({ playback: val })}
            />
          </div>
          <div style={{ width: 118 }}>
            <StudioSelect
              ariaLabel={t('textures.playback.order', '播放顺序')}
              disabled={rule !== master}
              value={master.order || 'sequential'}
              options={orderOptions}
              onChange={(val) => patch({ order: val })}
            />
          </div>
          {mode === 'interval' ? (
            <label className="tx-row" style={{ gap: 5 }}>
              <input
                type="number"
                className="tx-num-input"
                min={1}
                max={3600}
                disabled={rule !== master}
                value={master.interval_seconds ?? 10}
                onChange={(e) => patch({ interval_seconds: Number(e.target.value) })}
              />
              <span className="tx-muted">{t('textures.playback.seconds', '秒')}</span>
            </label>
          ) : null}

          <div className="tx-spacer" />

          <div className="tx-row" style={{ gap: 5 }}>
            <Button
              size="small"
              icon={<SkipPrevIcon size={12} />}
              disabled={
                incomplete ||
                loading ||
                exhausted ||
                !(player.current?.canGoBack ?? (master.order !== 'shuffle' && count > 1))
              }
              title={t('textures.playback.prev', '上一张')}
              aria-label={t('textures.playback.prev', '上一张')}
              onClick={() => void advance(true)}
            />
            <Button
              size="small"
              appearance={play ? 'primary' : 'secondary'}
              icon={
                exhausted ? (
                  <RotateCcwIcon size={12} />
                ) : play ? (
                  <PauseIcon size={12} />
                ) : (
                  <PlayIcon size={12} />
                )
              }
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
                setPlay(!play);
              }}
            >
              {exhausted
                ? t('textures.playback.reset', '重置试播')
                : play
                  ? t('textures.playback.pause', '暂停')
                  : t('textures.playback.rehearse', '试播')}
            </Button>
            <Button
              size="small"
              icon={<SkipNextIcon size={12} />}
              disabled={!current || incomplete || loading || exhausted}
              title={t('textures.playback.next', '下一张')}
              aria-label={t('textures.playback.next', '下一张')}
              onClick={() => void advance()}
            />
            {mode === 'on_enter' ? (
              <Button
                size="small"
                disabled={!play || loading || exhausted}
                onClick={() => void advance()}
              >
                {t('textures.playback.simulateEnter', '模拟再次进入')}
              </Button>
            ) : null}
          </div>
        </div>

        {incomplete || loading || player.current ? (
          <div className="tx-row" style={{ gap: 6 }}>
            {incomplete ? (
              <StatusPill tone="warning">
                {t('textures.playback.incompleteSync', '请选择唯一主目标并补齐同步行后试播')}
              </StatusPill>
            ) : null}
            {loading ? (
              <div className="tx-loading-inline">
                <Spinner size="extra-small" />
                <Text size={200}>{t('textures.playback.preparingRow', '正在准备整行…')}</Text>
              </div>
            ) : null}
            {player.current ? (
              <StatusPill tone="neutral">
                {t('textures.playback.usableCount', '可用 {{ok}} / {{total}}', {
                  ok: count - player.current.failures.size,
                  total: count,
                })}
              </StatusPill>
            ) : null}
          </div>
        ) : null}

        {player.current && player.current.failures.size > 0 ? (
          <StudioCard tone="warn" padding="8px 10px">
            <div className="tx-stack-sm">
              {Array.from(player.current.failures).map(([row, reason]) => (
                <div key={row} className="tx-muted">
                  {t('textures.playback.skippedRow', '已跳过第 {{row}} 行 · {{reason}}', {
                    row: row + 1,
                    reason,
                  })}
                </div>
              ))}
            </div>
          </StudioCard>
        ) : null}
      </div>

      {/* Sync Group Card */}
      <div className="tx-subcard">
        <div className="tx-row-between">
          <Text weight="semibold" size={200}>
            {t('textures.sync.heading', '多目标同步组')}
          </Text>
          {rule.group ? (
            <StatusPill tone="info">
              {t('textures.sync.columnsCount', '{{count}} 个联动目标', { count: columns.length })}
            </StatusPill>
          ) : null}
        </div>

        <div className="tx-row">
          <Input
            size="small"
            list="tx-sync-groups-datalist"
            style={{ width: 170 }}
            placeholder={t('textures.sync.groupPlaceholder', '输入同步组 ID…')}
            value={rule.group || ''}
            onChange={(_, data) => patch({ group: data.value })}
          />
          <datalist id="tx-sync-groups-datalist">
            {existingGroups.map((g) => (
              <option key={g} value={g} />
            ))}
          </datalist>

          {rule.group ? (
            <>
              <Switch
                checked={!!rule.master}
                label={t('textures.sync.master', '主目标')}
                onChange={(_, data) => patch({ master: Number(data.checked) })}
              />
              <Button
                size="small"
                onClick={() =>
                  updateFrames([
                    ...frames,
                    {
                      id: crypto.randomUUID(),
                      name: t('textures.originalShort', '原图'),
                      source: '',
                      original: true,
                      width: rule.width,
                      height: rule.height,
                    },
                  ])
                }
              >
                {t('textures.sync.addOriginalRow', '添加原图行')}
              </Button>
              <Button
                size="small"
                disabled={!current || !count}
                onClick={() =>
                  current &&
                  updateFrames(
                    Array.from({ length: count }, (_, j) => ({
                      ...current,
                      rowId: current.rowId || current.id,
                      id: j === i ? current.id : crypto.randomUUID(),
                    })),
                  )
                }
              >
                {t('textures.sync.fillColumn', '固定当前图到整列')}
              </Button>
            </>
          ) : null}
        </div>

        {rule.group && count > 0 ? (
          <>
            <div className="tx-sync-table-wrap">
              <table className="tx-sync-table">
                <thead>
                  <tr>
                    <th>{t('textures.sync.rowCol', '方案')}</th>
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
                    <tr key={row} data-active={i === row ? '1' : undefined}>
                      <td>
                        <Button
                          size="small"
                          appearance={i === row ? 'primary' : 'subtle'}
                          onClick={() => jump(row)}
                        >
                          #{row + 1}
                        </Button>
                      </td>
                      {columns.map((c) => (
                        <td key={c.id}>
                          {c.frames[row]?.name || (
                            <StatusPill tone="warning">
                              {t('textures.sync.missingCell', '缺图')}
                            </StatusPill>
                          )}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="tx-sync-previews">
              {columns.map((c, j) => (
                <div key={c.id} className="tx-sync-preview-cell">
                  <span className="tx-strip-name" title={c.name}>
                    {c.master ? '★ ' : ''}
                    {c.name}
                  </span>
                  {exhausted ? (
                    <StatusPill tone="neutral">—</StatusPill>
                  ) : loaded ? (
                    loaded[j] ? (
                      <img src={loaded[j]} alt={c.name} />
                    ) : (
                      <StatusPill tone="neutral">{t('textures.useOriginal', '使用原图')}</StatusPill>
                    )
                  ) : c.frames[i] ? (
                    <Frame small id={draft.id} frame={c.frames[i]} rule={c} />
                  ) : (
                    <StatusPill tone="warning">{t('textures.sync.missingCell', '缺图')}</StatusPill>
                  )}
                </div>
              ))}
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}
