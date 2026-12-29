import { compatibleGeometry } from './geometry';
import { useEffect, useState } from 'react';
import { call } from '../../rpc/client';
import type { TextureDraft, TextureFrame, TextureRule } from '../../rpc/schema';

// Reuse a user-selected target only. Never inherit a source path or a condition from another project.
export function MappingReview({
  draft,
  projects,
  apply,
}: {
  draft: TextureDraft;
  projects: string[];
  apply: (rule: TextureRule, original: string) => void;
}) {
  const [project, chooseProject] = useState('');
  const [saved, load] = useState<TextureDraft>();
  const [binding, chooseBinding] = useState('');
  const [source, chooseSource] = useState('');
  const [fit, resize] = useState<NonNullable<TextureFrame['fit']>>('contain');
  const [error, fail] = useState('');
  const [pair, show] = useState<{ original: string; replacement: string }>();
  const rule = saved?.rules.find((r) => r.id === binding);
  const frame = draft.rows.find((r) => r.id === source && !r.excluded && !r.error);
  useEffect(() => {
    if (!project) return;
    let live = true;
    void call('textures.load', { id: project })
      .then((value) => {
        if (live) load(value);
      })
      .catch((e) => {
        if (live) fail(String(e));
      });
    return () => {
      live = false;
    };
  }, [project]);
  useEffect(() => {
    let live = true;
    show(undefined);
    fail('');
    if (!rule || !frame) return;
    const { assetId, version, width, height } = rule;
    if (assetId == null || !version) {
      fail('缺少可核对的资源版本，请重新选择资源或拾取控件。');
      return;
    }
    async function review(
      target: TextureRule,
      material: TextureFrame,
      assetId: number,
      version: string,
    ) {
      const versions = await call('textures.versions');
      if (!versions.some((v) => v.current && v.version === version))
        throw new Error('游戏索引已变化，请重新选择资源。');
      const detail = await call('textures.detail', { assetId, version });
      if (
        detail.target !== target.target ||
        detail.name !== target.name ||
        detail.width !== width ||
        detail.height !== height ||
        detail.texture !== target.texture ||
        detail.rect !== target.rect ||
        !compatibleGeometry(target, { ...detail, uv: target.uv }) ||
        (detail.kind === 'Sprite') !== (target.type === 'Sprite')
      )
        throw new Error('目标信息已变化，请重新选择资源。');
      const replacement = await call('textures.preview', {
        id: draft.id,
        frame: { ...material, fit },
        size: [width, height],
      });
      if (live) show({ original: detail.preview, replacement });
    }
    void review(rule, frame, assetId, version).catch((e) => {
      if (live) fail(String(e));
    });
    return () => {
      live = false;
    };
  }, [rule, frame, fit, draft.id]);
  function accept() {
    if (!pair || !frame || !rule) return;
    const {
      assetId,
      version,
      width,
      height,
      name,
      target,
      type,
      texture,
      rect,
      border,
      scope,
      page,
      control,
      uv,
      all,
    } = rule;
    apply(
      {
        id: crypto.randomUUID(),
        assetId,
        version,
        width,
        height,
        name,
        target,
        type,
        texture,
        rect,
        border,
        textureWidth: rule.textureWidth,
        textureHeight: rule.textureHeight,
        pivot: rule.pivot,
        ppu: rule.ppu,
        scope,
        page,
        control,
        uv,
        all,
        frames: [{ ...frame, fit }],
      },
      pair.original,
    );
    chooseSource('');
    show(undefined);
  }
  return (
    <details>
      <summary>从已保存草稿复用绑定</summary>
      <p>选择原草稿中的目标，再指定本次素材。只复用目标，播放和条件方案由当前工程设置。</p>
      <div className="tx-line">
        <select
          aria-label="映射来源草稿"
          value={project}
          onChange={(e) => {
            chooseProject(e.target.value);
            chooseBinding('');
            load(undefined);
            show(undefined);
            fail('');
          }}
        >
          <option value="">选择草稿</option>
          {projects.map((k) => (
            <option key={k} value={k}>
              {k}
            </option>
          ))}
        </select>
        {saved && (
          <>
            <strong>{saved.name}</strong>
            <select
              aria-label="已保存的绑定"
              value={binding}
              onChange={(e) => {
                chooseBinding(e.target.value);
                show(undefined);
              }}
            >
              <option value="">选择已确认的目标</option>
              {saved.rules.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name} · {r.page || r.target} · {r.width} × {r.height}
                </option>
              ))}
            </select>
          </>
        )}
        <select
          aria-label="映射替换素材"
          value={source}
          onChange={(e) => {
            chooseSource(e.target.value);
            show(undefined);
          }}
        >
          <option value="">选择本次素材</option>
          {draft.rows
            .filter((f) => !f.error && !f.excluded)
            .map((f) => (
              <option key={f.id} value={f.id}>
                {f.name} · {f.section} {f.condition}
              </option>
            ))}
        </select>
        <select
          aria-label="映射尺寸策略"
          value={fit}
          onChange={(e) => {
            resize(e.target.value as typeof fit);
            show(undefined);
          }}
        >
          <option value="contain">透明补边</option>
          <option value="crop">等比裁切</option>
          <option value="stretch">拉伸</option>
        </select>
      </div>
      {error && <p role="alert">{error}</p>}
      {pair && rule && frame && (
        <>
          <small>
            {rule.target} · {rule.version}
          </small>
          <div className="tx-pair">
            <img className="tx-preview" src={pair.original} alt="映射原图" />
            <img className="tx-preview" src={pair.replacement} alt="映射替换预览" />
          </div>
          <button onClick={accept}>
            确认新增绑定 · {rule.scope === 'resource' ? '所有匹配位置' : rule.control}
          </button>
        </>
      )}
    </details>
  );
}
