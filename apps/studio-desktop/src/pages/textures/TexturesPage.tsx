import { ImportReview, ReleaseReview } from './ReleaseReview';
import { compatibleGeometry } from './geometry';
import { useEffect, useRef, useState } from 'react';
import { call } from '../../rpc/client';
import type { TextureDraft, TextureRule, TextureFrame, TexturePackage } from '../../rpc/schema';
import { PluginNotice, usePlugin } from './PluginCard';
import { Resources } from './Resources';
import { PickRecord } from './PickRecord';
import { Timeline } from './Timeline';
import { MappingReview } from './MappingReview';

function empty(): TextureDraft {
  return {
    id: crypto.randomUUID(),
    name: '新建贴图包',
    version: '1.0',
    author: '',
    priority: 0,
    rows: [],
    rules: [],
  };
}
const session = {
  draft: empty(),
  page: 0,
  rebinding: false,
  index: 0,
  history: [] as TextureDraft[],
  originals: new Map<string, string>(),
};
export default function TexturesPage() {
  const plugin = usePlugin();
  const [page, tab] = useState(session.page);
  const [draft, set] = useState(session.draft);
  const [index, choose] = useState(session.index);
  const [library, list] = useState<{
    packages: TexturePackage[];
    drafts: string[];
    legacy: string[];
    picks: TextureRule[];
    pickErrors?: string[];
    linkErrors?: string[];
  }>({ packages: [], drafts: [], legacy: [], picks: [] });
  const [releaseJob, track] = useState('');
  const [incoming, setIncoming] = useState<{ path: string; info: TexturePackage }>();
  const [review, setReview] = useState<{
    draft: TextureDraft;
    info: TexturePackage;
    deploy: boolean;
  }>();
  const [report, setReport] = useState('');
  const [message, note] = useState('');
  const refreshSequence = useRef(0);
  const [rowFilter, filterRows] = useState('all');
  const [branchGroup, filterGroup] = useState('');
  const [busy, run] = useState(false);
  const rule = draft.rules[index];
  const live = plugin.status.live;
  const [sourcePreview, preview] = useState('');
  useEffect(() => {
    preview('');
    if (!rule?.version || !rule.assetId || session.originals.has(rule.id)) return;
    let live = true;
    void call('textures.detail', { version: rule.version, assetId: rule.assetId })
      .then((r) => {
        if (live) preview(r.preview);
      })
      .catch(() => {
        if (live) note('原图索引已变化，请重新绑定。');
      });
    return () => {
      live = false;
    };
  }, [rule?.id]);
  const id = draft.id;
  function go(n: number) {
    tab((session.page = n));
  }
  function focus(i: number) {
    choose((session.index = i));
  }
  function edit(p: Partial<TextureDraft>) {
    session.history.push(session.draft);
    if (session.history.length > 50) session.history.shift();
    set((session.draft = { ...session.draft, ...p }));
  }
  function load(d: TextureDraft) {
    session.rebinding = false;
    session.history = [];
    filterGroup('');
    filterRows('all');
    set((session.draft = d));
    focus(0);
  }
  function patch(p: Partial<TextureRule>) {
    edit({ rules: draft.rules.map((r, i) => (i === index ? { ...r, ...p } : r)) });
  }
  function bind(r: TextureRule, original?: string) {
    const key = crypto.randomUUID();
    if (original) session.originals.set(key, original);
    if (rule && session.rebinding) {
      session.rebinding = false;
      const {
        frames,
        group,
        master,
        playback,
        order,
        interval_seconds,
        rank,
        variant,
        values,
        fallback,
      } = rule;
      edit({
        rules: draft.rules.map((v, j) =>
          j === index
            ? {
                ...r,
                id: key,
                frames,
                group,
                master,
                playback,
                order,
                interval_seconds,
                rank,
                variant,
                values,
                fallback,
              }
            : v,
        ),
      });
    } else {
      edit({ rules: [...draft.rules, { ...r, id: key, frames: [] }] });
      focus(draft.rules.length);
    }
    go(draft.rows.length ? 2 : 1);
  }
  const listSequence = useRef(0);
  const picksHeading = useRef<HTMLElement>(null);
  async function refresh() {
    const sequence = ++listSequence.current;
    const result = await call('textures.list');
    if (sequence === listSequence.current) list(result);
  }
  useEffect(() => {
    let pending = false;
    async function reread() {
      if (pending || document.hidden) return;
      pending = true;
      try {
        await refresh();
      } catch (error) {
        note(String(error));
      } finally {
        pending = false;
      }
    }
    window.addEventListener('focus', reread);
    const timer = live?.instance ? window.setInterval(reread, 4000) : undefined;
    return () => {
      window.removeEventListener('focus', reread);
      window.clearInterval(timer);
    };
  }, [live?.instance]);
  async function syncPackage(p: TexturePackage, disabled: boolean) {
    const sequence = ++refreshSequence.current;
    if (!plugin.status.live?.instance) {
      note(plugin.status.state === 'offline' ? '已保存，下次启动游戏加载' : '已保存，游戏未确认');
      return;
    }
    note(`正在等待游戏确认 ${p.name}…`);
    const reply = await call('textures.refresh', {
      id: p.id,
      revision: p.revision,
      disabled,
    }).catch((error) => {
      if (sequence === refreshSequence.current) throw error;
    });
    if (!reply || sequence !== refreshSequence.current) return;
    plugin.recheck();
    const labels: Record<string, string> = {
      applied: '已应用',
      partial: '部分已应用',
      skipped: '已跳过，请核对原图或恢复状态',
      disabled: '已停用',
      waiting: '等待目标页面',
      loading: '图片加载中，请查看包内各目标的生效状态',
      conflict: '存在冲突',
      failed: '加载失败',
      stale: '游戏状态与请求不一致',
      unconfirmed: '游戏未确认',
    };
    note(
      `${p.name} · ${labels[reply.result] ?? '游戏未确认'} · 命中 ${reply.hits ?? '—'} · 等待 ${reply.waiting ?? '—'} · 跳过 ${reply.skipped ?? '—'} · 冲突 ${reply.conflicts ?? '—'} · 失败 ${reply.failures ?? '—'}`,
    );
  }
  async function task(fn: () => Promise<void>) {
    run(true);
    note('');
    try {
      await fn();
    } catch (e) {
      note(String(e));
    } finally {
      run(false);
    }
  }
  async function add(paths: string[], efmi: boolean) {
    if (!paths.length) return;
    const rows = await call('textures.sources', { id, paths, efmi });
    if (session.draft.id !== id) return;
    edit({
      rows: [...session.draft.rows, ...rows],
      efmi: efmi ? [...(draft.efmi || []), ...paths] : draft.efmi,
    });
    if (!efmi && rule)
      edit({
        rules: session.draft.rules.map((r) =>
          r.id !== rule.id ? r : { ...r, frames: [...r.frames, ...rows.filter((f) => !f.error)] },
        ),
      });
    go(efmi ? 2 : 1);
    note(`已导入 ${rows.length} 项`);
  }
  useEffect(() => {
    void task(refresh);
    const queued = sessionStorage.getItem('textures-efmi');
    if (queued) {
      sessionStorage.removeItem('textures-efmi');
      void task(() => add(JSON.parse(queued), true));
    }
  }, []);
  useEffect(() => {
    const drop = (e: Event) =>
      void task(() => add((e as CustomEvent<string[]>).detail, page === 2));
    window.addEventListener('textures-drop', drop);
    return () => window.removeEventListener('textures-drop', drop);
  });
  async function pick(folder: boolean) {
    const result = folder
      ? await call('app.pickDirectory', {})
      : await call('app.pickFile', { multiple: true });
    if (result.path)
      await add(
        'paths' in result && Array.isArray(result.paths) ? result.paths : [result.path],
        page === 2,
      );
  }
  async function save() {
    await call('textures.save', { id, draft });
    await refresh();
    note('草稿已保存');
  }
  function conflictLines(info: TexturePackage) {
    return (info.conflicts || []).map(
      (c) =>
        `${c.group ? c.group + ' / ' : ''}${c.target} 与 ${c.source} 范围重叠 · ${c.winner ? '优先 ' + c.winner + (c.winningBinding ? ' / ' + c.winningBinding : '') : '同级冲突，需调整优先级或同级排序'}`,
    );
  }
  async function changePackage(
    options: { path: string; update?: boolean; newId?: string; priority?: number },
    enable?: TexturePackage,
  ) {
    const info = (await call('textures.package', { ...options, inspect: true })) as TexturePackage;
    const lines = conflictLines(info);
    if (info.conflicts?.some((c) => !c.winner)) throw new Error(lines.join('\n'));
    if (lines.length && !confirm([...lines, '确认以上覆盖范围？'].join('\n'))) return;
    const result = await call(
      'textures.package',
      enable
        ? { id: enable.id, enabled: true, confirmed: info.conflicts }
        : { ...options, confirmed: info.conflicts, confirmedUpdate: info.updateReview?.token },
    );
    await refresh();
    const updated = enable ? { ...enable, active: true } : (result as TexturePackage);
    await syncPackage(updated, updated.active === false);
  }
  async function taskCancel(jobId: string) {
    try {
      const { cancelled } = await call('job.cancel', { jobId });
      note(cancelled ? '正在取消…' : '正在完成写入或已结束');
    } catch (e) {
      note(String(e));
    }
  }
  async function prepareRelease(
    action: 'check' | 'export' | 'publish',
    options: {
      output?: string;
      confirmedUpdate?: string;
      confirmedScope?: string;
      update?: boolean;
      confirmed?: TexturePackage['conflicts'];
    } = {},
  ) {
    const { jobId } = await call('textures.release', { action, id, draft, ...options });
    track(jobId);
    setReport('');
    try {
      for (;;) {
        const { job } = await call('job.status', { jobId });
        if (!job) throw new Error('未找到贴图任务');
        if (job.status === 'running') {
          await new Promise((resolve) => setTimeout(resolve, 350));
          continue;
        }
        setReport(job.artifacts?.report || '');
        if (job.status === 'cancelled') throw new Error('已取消，未写入贴图包');
        if (!job.artifacts?.package || job.status !== 'done')
          throw new Error(job.error || '贴图任务失败');
        return JSON.parse(job.artifacts.package) as TexturePackage;
      }
    } finally {
      track('');
    }
  }
  async function release(deploy: boolean) {
    const info = await prepareRelease('check');
    if (session.draft !== draft) throw new Error('工程已更改，请重新预览');
    setReview({ draft, info, deploy });
  }
  async function finishRelease({ draft: checked, info, deploy }: NonNullable<typeof review>) {
    const ensureCurrent = () => {
      if (session.draft !== checked || draft !== checked) throw new Error('工程已更改，请重新预览');
    };
    ensureCurrent();
    const confirmedScope = info.reviewScope;
    if (!deploy) {
      const { path } = await call('app.pickDirectory', {});
      if (path) {
        ensureCurrent();
        await prepareRelease('export', { output: path, confirmedScope });
        note(`已导出 ${path}/${id}`);
      }
      return;
    }
    await save();
    ensureCurrent();
    const pkg = await prepareRelease('publish', {
      confirmedScope,
      update: !!info.updateReview,
      confirmedUpdate: info.updateReview?.token,
      confirmed: info.conflicts,
    });
    await refresh();
    await syncPackage(pkg, pkg.active === false);
  }
  function installedPackage(key: string) {
    return library.packages.find(
      (p) => p.active !== null && p.id?.toLowerCase() === key.toLowerCase(),
    );
  }
  async function importPackage() {
    const { path } = await call('app.pickDirectory', {});
    if (!path) return;
    const info = (await call('textures.package', { path, inspect: true })) as TexturePackage;
    if (info.updateReview) setIncoming({ path, info });
    else await changePackage({ path });
  }
  async function finishImport({ path, info }: NonNullable<typeof incoming>, copy: boolean) {
    const result = (await call(
      'textures.package',
      copy
        ? { path, newId: crypto.randomUUID(), disabled: true }
        : {
            path,
            update: true,
            confirmed: info.conflicts,
            confirmedUpdate: info.updateReview!.token,
          },
    )) as TexturePackage;
    await refresh();
    if (copy) note(`已另存为停用包 · ${result.id}`);
    else await syncPackage(result, !result.active);
  }
  function rowEdit(row: TextureFrame, p: Partial<TextureFrame>) {
    edit({ rows: draft.rows.map((f) => (f.id === row.id ? { ...f, ...p } : f)) });
  }
  const bound = new Set(draft.rules.flatMap((r) => r.frames.map((f) => f.rowId || f.id)));
  const pending = draft.rows.filter((f) => !f.excluded && !bound.has(f.id));
  const groups = new Map<string, TextureFrame[]>();
  for (const frame of draft.rows) {
    if (!frame.condition || !frame.alias) continue;
    const key = JSON.stringify([
      frame.importId,
      frame.entry,
      frame.ini,
      frame.section,
      frame.alias.toLowerCase(),
    ]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(frame);
  }
  const group = groups.get(branchGroup);
  const available =
    group
      ?.filter((f) => !f.error && !bound.has(f.id) && !f.excluded)
      .sort((a, b) => (a.branch ?? 0) - (b.branch ?? 0)) ?? [];
  const collisions = new Set(
    draft.rules
      .filter((r) =>
        draft.rules.some(
          (other) =>
            other !== r &&
            other.scope === r.scope &&
            (other.rank ?? 0) === (r.rank ?? 0) &&
            other.page === r.page &&
            other.control === r.control &&
            other.name === r.name &&
            other.type === r.type &&
            other.width === r.width &&
            other.height === r.height &&
            compatibleGeometry(r, other, true) &&
            (['texture', 'rect'] as const).every((k) => !r[k] || !other[k] || r[k] === other[k]),
        ),
      )
      .flatMap((r) => r.frames.map((f) => f.rowId || f.id)),
  );
  return (
    <div className="textures">
      <header className="tx-line">
        <strong>贴图</strong>
        {['游戏资源', '贴图模组', 'EFMI 转换'].map((name, i) => (
          <button key={name} aria-pressed={i === page} onClick={() => go(i)}>
            {name}
          </button>
        ))}
        <button
          onClick={() => {
            go(1);
            void task(refresh);
            requestAnimationFrame(() => picksHeading.current?.scrollIntoView({ block: 'start' }));
          }}
        >
          最近拾取 · {library.picks.length}
        </button>
        <span style={{ flex: 1 }} />
        {busy ? '处理中…' : draft.name}
      </header>
      <PluginNotice plugin={plugin} />
      {incoming && (
        <ImportReview
          info={incoming.info}
          conflicts={conflictLines(incoming.info)}
          close={(choice) => {
            setIncoming(undefined);
            if (choice !== 'cancel') void task(() => finishImport(incoming, choice === 'copy'));
          }}
        />
      )}
      {review && (
        <ReleaseReview
          {...review}
          update={!!review.info.updateReview}
          conflicts={conflictLines(review.info)}
          close={(confirmed) => {
            setReview(undefined);
            if (confirmed) void task(() => finishRelease(review));
          }}
        />
      )}
      {releaseJob && (
        <div className="tx-line">
          <button onClick={() => taskCancel(releaseJob)}>取消贴图任务</button>
        </div>
      )}
      {report && (
        <div className="tx-line">
          <button
            onClick={() => call('app.openPath', { path: report }).catch((e) => note(String(e)))}
          >
            打开贴图报告
          </button>
        </div>
      )}
      {message && (
        <div className="tx-line" role="status">
          <button onClick={() => note('')}>×</button>
          {message}
        </div>
      )}
      {page === 0 ? (
        <Resources
          draft={draft}
          bind={bind}
          fail={note}
          append={(rules, rows) => {
            session.rebinding = false;
            edit({ rules: [...draft.rules, ...rules], rows: [...draft.rows, ...rows] });
            focus(draft.rules.length);
            go(1);
          }}
        />
      ) : (
        <div className="tx-grid tx-editor">
          <aside className="tx-scroll">
            <button
              onClick={() => {
                if (!draft.rows.length || confirm('已保存草稿？未保存的修改将丢失。'))
                  load(empty());
              }}
            >
              ＋ 新建贴图包
            </button>
            <strong>草稿</strong>
            {library.drafts.map((key) => (
              <button
                key={key}
                onClick={() => task(async () => load(await call('textures.load', { id: key })))}
              >
                {key === id ? draft.name : key}
              </button>
            ))}
            {library.linkErrors?.map((error) => (
              <small key={error}>{error}</small>
            ))}
            <strong ref={picksHeading}>最近拾取</strong>
            {!library.picks.length && (
              <small>游戏中锁定控件后，点击「发送到 Studio」或「导出原图」。</small>
            )}
            <button onClick={() => task(refresh)}>重新读取</button>
            {library.pickErrors?.map((error) => (
              <small key={error}>{error}</small>
            ))}
            {library.picks.map((p) => (
              <PickRecord
                key={p.id}
                pick={p}
                bind={bind}
                remove={() =>
                  task(async () => {
                    await call('textures.package', { removePick: p.id });
                    await refresh();
                  })
                }
              />
            ))}
            <strong>本地贴图包</strong>
            <button onClick={() => task(importPackage)}>导入贴图包目录</button>
            {library.packages
              .filter((p) => p.active === null)
              .map((p) => (
                <article key={p.path}>
                  <b>旧路径 · {p.name || p.folder}</b>
                  <small>{p.path}</small>
                  {p.error ? (
                    <small>无法迁移：{p.error}</small>
                  ) : installedPackage(p.id) ? (
                    <small>
                      已存在同 ID 的包，保留旧目录且不重复加载。请用「导入贴图包目录」比较或另存。
                    </small>
                  ) : (
                    <>
                      <small>迁移后启用副本，保留旧目录。</small>
                      <button onClick={() => task(() => changePackage({ path: p.path }))}>
                        迁移副本
                      </button>
                    </>
                  )}
                </article>
              ))}
            {library.packages
              .filter((p) => p.active !== null)
              .map((p) => (
                <article key={p.path}>
                  {p.error || (
                    <>
                      {p.coverPreview && <img width={70} src={p.coverPreview} alt="封面" />}
                      <b>
                        {p.name} {p.version}
                      </b>
                      <small>
                        {p.author} · 优先级 {p.priority} · {p.active ? '已启用' : '已停用'}
                      </small>
                      <button
                        onClick={() =>
                          task(async () => {
                            if (draft.rows.length && !confirm('打开该工程？请确认当前修改已保存。'))
                              return;
                            if (library.drafts.includes(p.id))
                              load(await call('textures.load', { id: p.id }));
                            else
                              load(
                                (await call('textures.package', {
                                  path: p.path,
                                  edit: true,
                                })) as TextureDraft,
                              );
                            await refresh();
                          })
                        }
                      >
                        编辑
                      </button>
                      {p.rules.map((r) => {
                        const key = `${p.id}/${p.revision || ''}/${r.id}`;
                        const seen = live?.observed?.[key];
                        const status = !live?.instance
                          ? '插件未连接'
                          : seen?.changed
                            ? '原图已变化，请重新拾取'
                            : seen?.ambiguous
                              ? `同路径匹配 ${seen.matches} 个控件，已暂停`
                              : live.active?.[key]
                                ? `实际生效 ${live.active[key]} 处`
                                : seen?.matches
                                  ? '已发现，当前未覆盖'
                                  : '等待页面加载';
                        return (
                          <small key={r.id}>
                            {r.name} · {r.scope === 'control' ? '单控件' : '全部匹配'} ·{' '}
                            {r.files.length} 张 · 同级排序 {r.rank ?? 0}
                            {p.active && ' · ' + status}
                            {p.active &&
                              seen?.paths.map((path) => (
                                <span key={path}>
                                  <br />
                                  {path}
                                </span>
                              ))}
                          </small>
                        );
                      })}
                      <button
                        onClick={() =>
                          task(async () => {
                            if (!p.active)
                              return changePackage(
                                { path: p.path },
                                p.active === false ? p : undefined,
                              );
                            await call('textures.package', { id: p.id, enabled: false });
                            await refresh();
                            if (p.active !== null) await syncPackage(p, p.active);
                          })
                        }
                      >
                        {p.active ? '停用' : '启用'}
                      </button>
                      <button
                        onClick={() =>
                          task(async () => {
                            const priority = prompt('优先级', String(p.priority));
                            if (priority !== null) {
                              await changePackage({
                                path: p.path,
                                update: true,
                                priority: Number(priority),
                              });
                            }
                          })
                        }
                      >
                        优先级
                      </button>
                      {p.active !== null && (
                        <button
                          onClick={() =>
                            task(async () => {
                              const model = p.linkedModel
                                ? confirm(`解除与 ${p.linkedModel} 的关联？两个包都会保留。`)
                                  ? ''
                                  : null
                                : prompt('关联 EFF 模型目录名');
                              if (model !== null) {
                                await call('textures.package', { id: p.id, model });
                                await refresh();
                                note(model ? '已关联 ' + model : '已解除关联');
                              }
                            })
                          }
                        >
                          {p.linkedModel ? `解除联动 · ${p.linkedModel}` : '联动'}
                        </button>
                      )}
                      {p.active !== null && (
                        <button
                          disabled={!plugin.status.live?.instance}
                          onClick={() => task(() => syncPackage(p, !p.active))}
                        >
                          热刷新
                        </button>
                      )}
                    </>
                  )}
                </article>
              ))}
            {library.legacy.map((name) => (
              <small key={name}>旧版 · {name}</small>
            ))}
          </aside>
          <section className="tx-scroll">
            <div className="tx-line">
              <input
                value={draft.name}
                placeholder="包名"
                onChange={(e) => edit({ name: e.target.value })}
              />
              <input
                value={draft.author}
                placeholder="作者"
                onChange={(e) => edit({ author: e.target.value })}
              />
              <input
                type="number"
                aria-label="优先级"
                value={draft.priority}
                onChange={(e) => edit({ priority: Number(e.target.value) })}
              />
              <input
                value={draft.version}
                aria-label="版本"
                onChange={(e) => edit({ version: e.target.value })}
              />
            </div>
            <div className="tx-line">
              <button
                onClick={() => {
                  session.rebinding = false;
                  go(0);
                }}
              >
                ＋ 浏览游戏资源
              </button>
              {rule && (
                <button
                  onClick={() => {
                    session.rebinding = true;
                    go(0);
                    note('选择新的目标将保留当前素材和播放设置。');
                  }}
                >
                  重新绑定
                </button>
              )}
              {draft.rules.map((r, i) => (
                <button key={r.id} aria-pressed={i === index} onClick={() => focus(i)}>
                  {r.name}
                </button>
              ))}
              {rule && (
                <button
                  onClick={() => {
                    edit({ rules: draft.rules.filter((r) => r !== rule) });
                    focus(0);
                  }}
                >
                  删除目标
                </button>
              )}
            </div>
            {page === 2 && (
              <MappingReview
                key={id}
                draft={draft}
                projects={library.drafts}
                apply={(binding, original) => {
                  session.rebinding = false;
                  session.originals.set(binding.id, original);
                  edit({ rules: [...draft.rules, binding] });
                  focus(draft.rules.length);
                  note('已加入当前草稿，可撤销。');
                }}
              />
            )}
            {rule ? (
              <Timeline
                key={rule.id}
                draft={draft}
                rule={rule}
                original={session.originals.get(rule.id) || sourcePreview}
                patch={patch}
              />
            ) : (
              <p>从游戏资源或最近拾取选择目标。可先导入素材并保存未绑定草稿。</p>
            )}
            <div className="tx-line">
              <button disabled={busy} onClick={() => task(save)}>
                保存草稿
              </button>
              <button
                disabled={!session.history.length}
                onClick={() => {
                  set((session.draft = session.history.pop()!));
                  focus(0);
                }}
              >
                撤销
              </button>
              <button disabled={busy} onClick={() => task(() => release(false))}>
                预览并导出
              </button>
              <button
                className="tx-primary"
                disabled={
                  busy ||
                  !['offline', 'connected', 'update', 'disconnected'].includes(plugin.status.state)
                }
                onClick={() => task(() => release(true))}
              >
                发布到游戏
              </button>
            </div>
          </section>
          <section className="tx-scroll">
            <strong>{page === 2 ? 'EFMI 转换工作单' : '素材'}</strong>
            <div className="tx-line">
              <button onClick={() => task(() => pick(false))}>
                {page === 2 ? '选择压缩包' : '添加图片'}
              </button>
              <button onClick={() => task(() => pick(true))}>导入文件夹</button>
            </div>
            {draft.efmi?.length && (
              <button
                onClick={() =>
                  task(async () => {
                    const result = await call('queue.ingest', {
                      paths: draft.efmi!,
                      targetEcosystem: 'eff',
                      deploy: false,
                    });
                    note(`已加入 EFF 队列 ${result.added.length} 项`);
                  })
                }
              >
                模型与材质送 EFF 转换队列
              </button>
            )}
            <p>
              待确认 {pending.filter((r) => !r.error).length} · 不支持{' '}
              {pending.filter((r) => r.error).length} · 已绑定{' '}
              {draft.rows.filter((f) => bound.has(f.id)).length}
            </p>
            <select value={rowFilter} onChange={(e) => filterRows(e.target.value)}>
              <option value="all">全部</option>
              <option value="bound">已绑定</option>
              <option value="pending">未绑定</option>
              <option value="conflict">目标冲突 ({collisions.size})</option>
              <option value="missing">缺文件</option>
              <option value="unsupported">不支持</option>
              <option value="unused">未引用</option>
              <option value="excluded">已排除</option>
            </select>
            {groups.size > 0 && (
              <div className="tx-line">
                <select
                  aria-label="变体分组"
                  value={group ? branchGroup : ''}
                  onChange={(e) => {
                    filterGroup(e.target.value);
                    filterRows('all');
                  }}
                >
                  <option value="">全部变体分组</option>
                  {Array.from(groups, ([key, rows]) => (
                    <option key={key} value={key}>
                      {rows[0].trace?.length ? `${rows[0].entry} → ` : ''}
                      {rows[0].ini} · {rows[0].section} · {rows[0].alias} ({rows.length})
                    </option>
                  ))}
                </select>
                {group && (
                  <button
                    disabled={!rule || !available.length || !!rule.group}
                    onClick={() =>
                      patch({
                        frames: [...rule.frames, ...available],
                        variant: 'manual',
                        playback: 'manual',
                      })
                    }
                  >
                    按源顺序加入本组未绑定项 · 手动切换 ({available.length})
                  </button>
                )}
              </div>
            )}
            {(group || draft.rows)
              .filter(
                (f) =>
                  rowFilter === 'all' ||
                  (rowFilter === 'unused' && f.unreferenced) ||
                  (rowFilter === 'conflict' && collisions.has(f.id)) ||
                  rowFilter ===
                    (bound.has(f.id)
                      ? 'bound'
                      : f.excluded
                        ? 'excluded'
                        : f.error === 'missing'
                          ? 'missing'
                          : f.error
                            ? 'unsupported'
                            : 'pending'),
              )
              .map((f) => (
                <article key={f.id}>
                  <b>{f.name}</b>
                  {collisions.has(f.id) && <strong> · 目标冲突</strong>}
                  {draft.rules.map(
                    (r, i) =>
                      r.frames.some((frame) => (frame.rowId || frame.id) === f.id) && (
                        <button key={r.id} onClick={() => focus(i)}>
                          定位目标 · {r.name}
                        </button>
                      ),
                  )}
                  <small>
                    {f.error || `${f.width} × ${f.height}`} {f.unreferenced ? '未引用' : ''}
                  </small>
                  <small>
                    {f.ini} {f.section} {f.alias} {f.condition}{' '}
                    {f.activeDefault ? ' · 默认命中' : ''}
                    {f.variables?.map((name) => (
                      <span key={name}>
                        {name} = {f.defaults?.[name] ?? '未知变量'}
                      </span>
                    ))}
                  </small>
                  {f.excerpt && (
                    <details>
                      <summary>
                        查看来源 · {f.ini}:{f.line}
                      </summary>
                      {!!f.trace?.length && (
                        <>
                          <small>入口 · {f.entry}</small>
                          <ol>
                            {f.trace.map((step, i) => (
                              <li key={i}>{step}</li>
                            ))}
                          </ol>
                        </>
                      )}
                      <pre style={{ whiteSpace: 'pre-wrap' }}>{f.excerpt}</pre>
                      <small>
                        {f.resourceIni} {f.resource} {f.file}
                      </small>
                    </details>
                  )}
                  <div className="tx-line">
                    {bound.has(f.id) ? (
                      '已绑定'
                    ) : (
                      <>
                        <button
                          disabled={!rule || !!f.error || f.excluded}
                          onClick={() =>
                            patch({
                              frames: [...rule.frames, f],
                              ...(f.condition && !rule.variant
                                ? { variant: 'manual', playback: 'manual' }
                                : {}),
                            })
                          }
                        >
                          加入当前目标
                        </button>
                        <button onClick={() => rowEdit(f, { excluded: !f.excluded })}>
                          {f.excluded ? '取消排除' : '排除'}
                        </button>
                      </>
                    )}
                    {!f.error && (
                      <button onClick={() => edit({ cover: f.source })}>
                        {draft.cover === f.source ? '✓ 封面' : '设为封面'}
                      </button>
                    )}
                  </div>
                </article>
              ))}
          </section>
        </div>
      )}
    </div>
  );
}
