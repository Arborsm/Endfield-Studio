import { useEffect, useRef } from 'react';
import type { TextureDraft, TexturePackage, TextureUpdate } from '../../rpc/schema';

const fits = { contain: '等比留边', crop: '等比裁切', stretch: '拉伸' };

const kinds = { added: '新增', modified: '修改', removed: '删除', unchanged: '未变' };

function UpdateImpact({ info }: { info: TexturePackage }) {
  const prior = info.updateReview!;
  function impact(row: TextureUpdate['progress'][number]) {
    if (row.effect === 'unknown') return '无法读取原进度';
    if (row.effect === 'detached') return '绑定或同步组已移除，保留记录但不再使用';
    if (row.effect === 'removed') return `当前项 ${row.current} 已删除，重新选择有效项`;
    return `保留 ${row.current} · ${row.before ? `第 ${row.before} 项 → ` : ''}第 ${row.after} 项`;
  }
  return (
    <section>
      <strong>更新影响 · {prior.active ? '保持启用' : '保持停用'}</strong>
      <p>
        版本 {prior.version || '—'} → {info.version || '—'}　优先级 {prior.priority} →{' '}
        {info.priority}
      </p>
      {prior.changes.map((c) => (
        <div key={c.id}>
          {kinds[c.kind]} · {c.previousName && c.previousName !== c.name && `${c.previousName} → `}
          {c.name}（{c.id}）
        </div>
      ))}
      <p>已保存的播放进度</p>
      {prior.progress.length ? (
        prior.progress.map((row) => (
          <div key={row.key}>
            {row.key} · {impact(row)}
          </div>
        ))
      ) : (
        <div>未找到原包的播放记录</div>
      )}
    </section>
  );
}

export function ImportReview({
  info,
  conflicts,
  close,
}: {
  info: TexturePackage;
  conflicts: string[];
  close: (choice: 'update' | 'copy' | 'cancel') => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="tx-review"
      aria-labelledby="tx-import-title"
      onCancel={() => close('cancel')}
    >
      <h2 id="tx-import-title">已安装同 ID 贴图包 · {info.id}</h2>
      <div className="tx-review-items">
        <UpdateImpact info={info} />
        {conflicts.map((text, index) => (
          <p key={index}>{text}</p>
        ))}
        <p>另存为新包会分配新 ID，副本先停用，不继承原包进度。</p>
      </div>
      <footer className="tx-line">
        <button onClick={() => close('cancel')}>取消</button>
        <button onClick={() => close('copy')}>另存为新包</button>
        <button
          className="tx-primary"
          disabled={info.conflicts?.some((c) => !c.winner)}
          onClick={() => close('update')}
        >
          更新现有包
        </button>
      </footer>
    </dialog>
  );
}

export function ReleaseReview({
  draft,
  info,
  deploy,
  update,
  conflicts,
  close,
}: {
  draft: TextureDraft;
  info: TexturePackage;
  deploy: boolean;
  update: boolean;
  conflicts: string[];
  close: (confirmed: boolean) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);
  const excluded = draft.rows.filter((row) => row.excluded);
  const action = deploy ? (update ? '更新现有包' : '发布到游戏') : '导出';
  const blocked = info.conflicts?.some((c) => !c.winner && (deploy || c.source === draft.id));
  return (
    <dialog
      ref={dialog}
      className="tx-review"
      aria-labelledby="tx-review-title"
      onCancel={() => close(false)}
    >
      <h2 id="tx-review-title">
        {draft.name} · {excluded.length ? '部分' : ''}
        {action}
      </h2>
      <p>
        {info.rules.length} 个目标 · 排除 {excluded.length} 项
      </p>
      <div className="tx-review-items">
        {deploy && info.updateReview && <UpdateImpact info={info} />}
        {conflicts.map((text, index) => (
          <p key={index}>{text}</p>
        ))}
        {info.rules.map((binding, index) => {
          const rule = draft.rules[index];
          const fixed = binding.fixed_item;
          const original = fixed === '@original';
          const frames = fixed ? rule.frames.filter((f) => f.id === fixed) : rule.frames;
          return (
            <details key={rule.id} open={!!fixed}>
              <summary>
                {rule.name} · {rule.width} × {rule.height} ·{' '}
                {rule.scope === 'control' ? rule.control : '所有匹配位置'} ·{' '}
                {original ? '回退到原图' : fixed ? '固定单图' : `${binding.files.length} 项`}
              </summary>
              {frames.map((f) => (
                <div key={f.id}>
                  {f.original
                    ? '使用原图'
                    : `${f.name} · ${f.width} × ${f.height} → ${fits[f.fit ?? 'contain']}`}
                  {f.region && ' · 已框选区域'}
                </div>
              ))}
            </details>
          );
        })}
        {!!excluded.length && (
          <section>
            <strong>以下素材不会导出</strong>
            {excluded.map((row) => (
              <div key={row.id}>
                {row.name} ·{' '}
                {row.error === 'missing'
                  ? '缺少文件'
                  : row.error === 'shader'
                    ? '自定义着色器'
                    : row.error || '用户排除'}{' '}
                {row.ini}
                {row.line && `:${row.line}`}
              </div>
            ))}
          </section>
        )}
      </div>
      <footer className="tx-line">
        <button onClick={() => close(false)}>返回编辑</button>
        <button className="tx-primary" disabled={blocked} onClick={() => close(true)}>
          确认{excluded.length ? '部分' : ''}
          {action}
        </button>
      </footer>
    </dialog>
  );
}
