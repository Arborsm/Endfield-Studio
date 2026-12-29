import { useState } from 'react';
import { atlasCandidate } from './geometry';
import { useJobStore } from '../../stores/jobStore';
import { call } from '../../rpc/client';
import type { TextureRule, TextureAsset, TextureDetail } from '../../rpc/schema';

export function PickRecord({
  pick,
  bind,
  remove,
}: {
  pick: TextureRule;
  bind: (target: TextureRule, original?: string) => void;
  remove: () => void;
}) {
  const [rows, list] = useState<TextureAsset[]>([]);
  const [detail, select] = useState<TextureDetail>();
  const [busy, wait] = useState(false);
  const [more, next] = useState(false);
  const [message, note] = useState('');
  const packed = pick.type === 'Sprite' && pick.texture === '';
  async function query(offset = 0, asset?: TextureAsset, save = false) {
    wait(true);
    note('');
    if (!save) select(undefined);
    try {
      const output = save ? (await call('app.pickDirectory', {})).path : undefined;
      if (save && !output) return;
      if (packed && asset) {
        const { assetId, version } = asset;
        const candidate = await call('textures.detail', { assetId, version, limit: 512 });
        if (!atlasCandidate(pick, candidate)) throw Error('候选与拾取的名称、尺寸或几何信息不符。');
        if (save && output) {
          const row = rows.find((r) => r.assetId === assetId && r.version === version);
          if (!row) throw Error('候选已变化，请重新查找原图。');
          const job = await call('textures.batch', { assets: [row], output });
          useJobStore.getState().upsertJob({ ...job, label: '导出已选 Sprite', kind: 'textures' });
          note(`已提交 ${assetId}.png，请在任务中心查看导出结果。`);
        } else select(candidate);
        return;
      }
      const result = await call(
        'textures.pick',
        asset
          ? {
              id: pick.id,
              assetId: asset.assetId,
              version: asset.version,
              output: output || undefined,
            }
          : { id: pick.id, offset },
      );
      if (Array.isArray(result)) {
        list(offset ? [...rows, ...result] : result);
        next(result.length === 20);
        if (!result.length && !offset) note('未找到对应原图，可保留记录并直接绑定控件。');
      } else if ('path' in result) note('原图已导出：' + result.path);
      else select(result);
    } catch (e) {
      note(String(e));
    } finally {
      wait(false);
    }
  }
  function useTarget(all = false) {
    if (all && !confirm('确认作用于所有匹配位置？同名且属性一致的控件都会被替换。')) return;
    const target = {
      ...pick,
      ...(detail
        ? {
            assetId: detail.assetId,
            version: detail.version,
            target: detail.target,
            border: detail.border ?? pick.border,
            pivot: detail.pivot ?? pick.pivot,
            ppu: detail.ppu ?? pick.ppu,
          }
        : {}),
    };
    bind(
      all ? { ...target, control: undefined, page: undefined, scope: 'resource', all: 1 } : target,
      detail?.preview,
    );
  }
  return (
    <article>
      <strong>
        {pick.name} · {pick.page}
      </strong>
      <small>
        {pick.control} · {pick.type} {pick.width} × {pick.height}
      </small>
      <small>
        {packed ? '游戏内图集' : pick.texture}{' '}
        {pick.textureWidth ? `${pick.textureWidth} × ${pick.textureHeight}` : ''}
      </small>
      <small>{pick.rect ? `矩形 ${pick.rect}` : pick.uv ? `UV ${pick.uv}` : ''}</small>
      {pick.border && <small>边框（左、下、右、上）{pick.border}</small>}
      {pick.pivot && (
        <small>
          轴心 {pick.pivot.join(', ')} · 每单位 {pick.ppu} 像素
        </small>
      )}
      {pick.dynamic ? (
        <p>动态纹理，来源不稳定，无法绑定或导出。</p>
      ) : (
        <>
          {pick.exportRequested && <p>游戏内请求导出，请先确认原图。</p>}
          <button disabled={busy} onClick={() => query()}>
            查找原图
          </button>
          {!!rows.length && (
            <details open>
              <summary>候选 {rows.length} · 请选择</summary>
              {rows.map((r) => (
                <button
                  key={r.assetId}
                  disabled={busy}
                  title={r.target}
                  aria-pressed={r.assetId === detail?.assetId}
                  onClick={() => query(0, r)}
                >
                  {r.target}
                  <small>{r.pathId}</small>
                </button>
              ))}
              {more && (
                <button disabled={busy} onClick={() => query(rows.length)}>
                  更多候选
                </button>
              )}
            </details>
          )}
          {detail && (
            <>
              {packed && (
                <p>游戏内图集与资源文件不同。请核对候选图和路径，绑定时保留游戏内坐标。</p>
              )}
              <img className="tx-preview" alt="拾取原图" src={detail.preview} />
              <button disabled={busy} onClick={() => query(0, detail, true)}>
                {packed ? '确认导出此候选图' : '确认导出原图'}
              </button>
            </>
          )}
          <button disabled={busy} onClick={() => useTarget()}>
            {detail ? (packed ? '确认候选并绑定' : '确认原图并绑定') : '仅绑定此控件'}
          </button>
          <button disabled={busy} onClick={() => useTarget(true)}>
            全部位置
          </button>
        </>
      )}
      <button
        onClick={() => navigator.clipboard.writeText(pick.name).catch((e) => note(String(e)))}
      >
        复制名称
      </button>
      <button disabled={busy} onClick={remove}>
        删除记录
      </button>
      {busy && <small>正在核对原图…</small>}
      {message && <small role="status">{message}</small>}
    </article>
  );
}
