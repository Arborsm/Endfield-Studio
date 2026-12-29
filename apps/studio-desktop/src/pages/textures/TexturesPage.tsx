/** Endfield Studio Texture Workshop — Resource Browser, Package Editor, and EFMI Conversion Hub. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input, Spinner, Text } from '@fluentui/react-components';
import {
  CheckIcon,
  CloseIcon,
  ConvertIcon,
  DownloadIcon,
  ExternalLinkIcon,
  FolderIcon,
  ImageIcon,
  InspectorToggleIcon,
  LinkIcon,
  PlusIcon,
  RefreshIcon,
  SaveIcon,
  SearchIcon,
  SidebarToggleIcon,
  SlidersIcon,
  TrashIcon,
  UndoIcon,
  UploadIcon,
} from '../../components/Icons';
import {
  PageContainer,
  PageHeader,
  StatusPill,
  StudioCard,
  StudioSelect,
} from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type {
  TextureDraft,
  TextureFrame,
  TexturePackage,
  TextureRule,
} from '../../rpc/schema';
import { compatibleGeometry } from './geometry';
import { MappingReview } from './MappingReview';
import { PickRecord } from './PickRecord';
import { PluginNotice, usePlugin } from './PluginCard';
import { ImportReview, ReleaseReview } from './ReleaseReview';
import { Resources } from './Resources';
import {
  ConfirmDialog,
  LinkModelDialog,
  PriorityDialog,
  type ConfirmDialogState,
} from './TextureDialogs';
import { Timeline } from './Timeline';

type LeftTab = 'packages' | 'picks' | 'drafts';

interface DraftMeta {
  name?: string;
  version?: string;
  rulesCount?: number;
  rowsCount?: number;
}

interface TextureLibraryState {
  packages: TexturePackage[];
  drafts: string[];
  draftMeta?: Record<string, DraftMeta>;
  legacy: string[];
  picks: TextureRule[];
  pickErrors?: string[];
  linkErrors?: string[];
}

function emptyDraft(defaultName = '新建贴图包'): TextureDraft {
  return {
    id: crypto.randomUUID(),
    name: defaultName,
    version: '1.0',
    author: '',
    priority: 0,
    rows: [],
    rules: [],
  };
}

const initialDraft = emptyDraft();

const session = {
  draft: initialDraft,
  savedSnapshot: JSON.stringify(initialDraft),
  page: 0,
  leftTab: 'packages' as LeftTab,
  rebinding: false,
  index: 0,
  history: [] as TextureDraft[],
  originals: new Map<string, string>(),
};

export default function TexturesPage() {
  const { t } = useTranslation();
  const plugin = usePlugin();

  const [page, setPage] = useState(session.page);
  const [leftTab, setLeftTab] = useState<LeftTab>(session.leftTab);
  const [leftRailOpen, setLeftRailOpen] = useState(true);
  const [rightRailOpen, setRightRailOpen] = useState(true);

  const [draft, setDraft] = useState(session.draft);
  const [savedSnapshot, setSavedSnapshot] = useState(session.savedSnapshot);
  const [index, setIndex] = useState(session.index);
  const [rebinding, setRebinding] = useState(session.rebinding);

  const [library, setLibrary] = useState<TextureLibraryState>({
    packages: [],
    drafts: [],
    draftMeta: {},
    legacy: [],
    picks: [],
  });
  const [releaseJob, setReleaseJob] = useState('');
  const [incoming, setIncoming] = useState<{ path: string; info: TexturePackage }>();
  const [review, setReview] = useState<{
    draft: TextureDraft;
    info: TexturePackage;
    deploy: boolean;
  }>();
  const [report, setReport] = useState('');
  const [message, setMessage] = useState('');
  const [messageTone, setMessageTone] = useState<'info' | 'warn' | 'ok'>('info');

  const [rowFilter, setRowFilter] = useState('all');
  const [rowSearch, setRowSearch] = useState('');
  const [branchGroup, setBranchGroup] = useState('');
  const [busy, setBusy] = useState(false);

  const [confirmState, setConfirmState] = useState<ConfirmDialogState | null>(null);
  const [priorityTarget, setPriorityTarget] = useState<TexturePackage | null>(null);
  const [linkTarget, setLinkTarget] = useState<TexturePackage | null>(null);

  const refreshSequence = useRef(0);
  const listSequence = useRef(0);

  const rule = draft.rules[index];
  const live = plugin.status.live;
  const isDirty = useMemo(() => JSON.stringify(draft) !== savedSnapshot, [draft, savedSnapshot]);
  const [sourcePreview, setSourcePreview] = useState('');

  function notify(text: string, tone: 'info' | 'warn' | 'ok' = 'info') {
    setMessage(text);
    setMessageTone(tone);
  }

  function go(n: number) {
    session.page = n;
    setPage(n);
  }

  function switchLeftTab(tab: LeftTab) {
    session.leftTab = tab;
    setLeftTab(tab);
  }

  function focusRule(i: number) {
    const clamped = Math.max(0, Math.min(i, Math.max(0, session.draft.rules.length - 1)));
    session.index = clamped;
    setIndex(clamped);
  }

  function setRebindFlag(val: boolean) {
    session.rebinding = val;
    setRebinding(val);
  }

  function edit(p: Partial<TextureDraft>) {
    session.history.push(session.draft);
    if (session.history.length > 50) session.history.shift();
    const next = { ...session.draft, ...p };
    session.draft = next;
    setDraft(next);
  }

  function loadDraft(d: TextureDraft) {
    setRebindFlag(false);
    session.history = [];
    setBranchGroup('');
    setRowFilter('all');
    setRowSearch('');
    session.draft = d;
    const snap = JSON.stringify(d);
    session.savedSnapshot = snap;
    setDraft(d);
    setSavedSnapshot(snap);
    focusRule(0);
  }

  function undo() {
    if (!session.history.length) return;
    const currentId = session.draft.rules[session.index]?.id;
    const prev = session.history.pop()!;
    session.draft = prev;
    setDraft(prev);
    const preservedIdx = currentId ? prev.rules.findIndex((r) => r.id === currentId) : -1;
    focusRule(preservedIdx >= 0 ? preservedIdx : Math.min(session.index, Math.max(0, prev.rules.length - 1)));
  }

  function patchRule(p: Partial<TextureRule>) {
    const activeIdx = session.index;
    edit({
      rules: session.draft.rules.map((r, i) => (i === activeIdx ? { ...r, ...p } : r)),
    });
  }

  useEffect(() => {
    setSourcePreview('');
    if (!rule?.version || !rule.assetId || session.originals.has(rule.id)) return;
    let alive = true;
    void call('textures.detail', { version: rule.version, assetId: rule.assetId })
      .then((r) => {
        if (alive) setSourcePreview(r.preview);
      })
      .catch(() => {
        if (alive) notify(t('textures.indexChangedRebind', '原图索引已变化，请重新绑定。'), 'warn');
      });
    return () => {
      alive = false;
    };
  }, [rule?.id, t]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'z') {
        const tag = (e.target as HTMLElement | null)?.tagName;
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
        if (session.history.length > 0 && page !== 0) {
          e.preventDefault();
          undo();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [page]);

  function bind(r: TextureRule, original?: string) {
    const key = crypto.randomUUID();
    if (original) session.originals.set(key, original);
    const activeRule = session.draft.rules[session.index];
    if (activeRule && session.rebinding) {
      setRebindFlag(false);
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
      } = activeRule;
      edit({
        rules: session.draft.rules.map((v, j) =>
          j === session.index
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
      const nextIdx = session.draft.rules.length;
      edit({ rules: [...session.draft.rules, { ...r, id: key, frames: [] }] });
      focusRule(nextIdx);
    }
    go(session.draft.rows.length ? 2 : 1);
  }

  async function refresh() {
    const sequence = ++listSequence.current;
    const result = await call('textures.list');
    if (sequence === listSequence.current) setLibrary(result);
  }

  useEffect(() => {
    let pending = false;
    async function reread() {
      if (pending || document.hidden) return;
      pending = true;
      try {
        await refresh();
      } catch (error) {
        notify(String(error), 'warn');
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
      notify(
        plugin.status.state === 'offline'
          ? t('textures.sync.savedOffline', '已保存，下次启动游戏时自动加载')
          : t('textures.sync.savedUnconfirmed', '已保存，游戏暂未确认'),
        'ok',
      );
      return;
    }
    notify(t('textures.sync.waitingConfirm', '正在等待游戏确认 {{name}}…', { name: p.name }), 'info');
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
      applied: t('textures.sync.applied', '已应用'),
      partial: t('textures.sync.partial', '部分已应用'),
      skipped: t('textures.sync.skipped', '已跳过，请核对原图或恢复状态'),
      disabled: t('textures.sync.disabled', '已停用'),
      waiting: t('textures.sync.waiting', '等待目标页面'),
      loading: t('textures.sync.loading', '图片加载中，请查看包内各目标的生效状态'),
      conflict: t('textures.sync.conflict', '存在冲突'),
      failed: t('textures.sync.failed', '加载失败'),
      stale: t('textures.sync.stale', '游戏状态与请求不一致'),
      unconfirmed: t('textures.sync.unconfirmed', '游戏未确认'),
    };
    const isWarn = ['conflict', 'failed', 'stale', 'skipped', 'unconfirmed'].includes(reply.result);
    notify(
      t(
        'textures.sync.summary',
        '{{name}} · {{status}} · 命中 {{hits}} · 等待 {{waiting}} · 跳过 {{skipped}} · 冲突 {{conflicts}} · 失败 {{failures}}',
        {
          name: p.name,
          status: labels[reply.result] ?? t('textures.sync.unconfirmed', '游戏未确认'),
          hits: reply.hits ?? '—',
          waiting: reply.waiting ?? '—',
          skipped: reply.skipped ?? '—',
          conflicts: reply.conflicts ?? '—',
          failures: reply.failures ?? '—',
        },
      ),
      isWarn ? 'warn' : 'ok',
    );
  }

  async function runTask(fn: () => Promise<void>) {
    setBusy(true);
    setMessage('');
    try {
      await fn();
    } catch (e) {
      notify(String(e), 'warn');
    } finally {
      setBusy(false);
    }
  }

  async function addSources(paths: string[], efmi: boolean) {
    if (!paths.length) return;
    const currentId = session.draft.id;
    const rows = await call('textures.sources', { id: currentId, paths, efmi });
    if (session.draft.id !== currentId) return;
    const activeRule = session.draft.rules[session.index];
    const nextPatch: Partial<TextureDraft> = {
      rows: [...session.draft.rows, ...rows],
      efmi: efmi ? [...(session.draft.efmi || []), ...paths] : session.draft.efmi,
    };
    if (!efmi && activeRule) {
      const validRows = rows.filter((f) => !f.error);
      if (validRows.length) {
        nextPatch.rules = session.draft.rules.map((r) =>
          r.id !== activeRule.id ? r : { ...r, frames: [...r.frames, ...validRows] },
        );
      }
    }
    edit(nextPatch);
    go(efmi ? 2 : 1);
    notify(t('textures.importedCount', '已导入 {{count}} 项素材', { count: rows.length }), 'ok');
  }

  const dropHandlerRef = useRef<(paths: string[]) => void>(() => {});
  dropHandlerRef.current = (paths: string[]) => {
    void runTask(() => addSources(paths, page === 2));
  };

  useEffect(() => {
    void runTask(refresh);
    const queued = sessionStorage.getItem('textures-efmi');
    if (queued) {
      sessionStorage.removeItem('textures-efmi');
      void runTask(() => addSources(JSON.parse(queued), true));
    }
  }, []);

  useEffect(() => {
    const onDrop = (e: Event) => dropHandlerRef.current((e as CustomEvent<string[]>).detail);
    window.addEventListener('textures-drop', onDrop);
    return () => window.removeEventListener('textures-drop', onDrop);
  }, []);

  async function pickFiles(folder: boolean) {
    const result = folder
      ? await call('app.pickDirectory', {})
      : await call('app.pickFile', { multiple: true });
    if (result.path) {
      await addSources(
        'paths' in result && Array.isArray(result.paths) ? result.paths : [result.path],
        page === 2,
      );
    }
  }

  async function saveDraft() {
    await call('textures.save', { id: session.draft.id, draft: session.draft });
    const snap = JSON.stringify(session.draft);
    session.savedSnapshot = snap;
    setSavedSnapshot(snap);
    await refresh();
    notify(t('textures.draftSaved', '草稿已保存'), 'ok');
  }

  function conflictLines(info: TexturePackage) {
    return (info.conflicts || []).map((c) =>
      c.winner
        ? t('textures.conflictWinner', '{{group}}{{target}} 与 {{source}} 范围重叠 · 优先 {{winner}}', {
            group: c.group ? `${c.group} / ` : '',
            target: c.target,
            source: c.source,
            winner: c.winner + (c.winningBinding ? ` / ${c.winningBinding}` : ''),
          })
        : t(
            'textures.conflictTie',
            '{{group}}{{target}} 与 {{source}} 范围重叠 · 同级冲突，需调整优先级或同级排序',
            {
              group: c.group ? `${c.group} / ` : '',
              target: c.target,
              source: c.source,
            },
          ),
    );
  }

  async function executePackageChange(
    options: { path: string; update?: boolean; newId?: string; priority?: number },
    info: TexturePackage,
    enable?: TexturePackage,
  ) {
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

  async function changePackage(
    options: { path: string; update?: boolean; newId?: string; priority?: number },
    enable?: TexturePackage,
  ) {
    const info = (await call('textures.package', { ...options, inspect: true })) as TexturePackage;
    const lines = conflictLines(info);
    if (info.conflicts?.some((c) => !c.winner)) {
      throw new Error(lines.join('\n'));
    }
    if (lines.length) {
      setConfirmState({
        title: t('textures.conflictConfirmTitle', '存在覆盖范围重叠'),
        description: t(
          'textures.conflictConfirmDesc',
          '该贴图包与已启用的其他贴图包覆盖同一目标，按当前优先级仍可生效。是否确认继续？',
        ),
        details: lines,
        confirmLabel: t('textures.conflictConfirmBtn', '确认覆盖并继续'),
        tone: 'warn',
        onConfirm: () => runTask(() => executePackageChange(options, info, enable)),
      });
      return;
    }
    await executePackageChange(options, info, enable);
  }

  async function cancelReleaseJob(jobId: string) {
    try {
      const { cancelled } = await call('job.cancel', { jobId });
      notify(
        cancelled
          ? t('textures.cancellingJob', '正在取消贴图任务…')
          : t('textures.committingOrDone', '任务正在完成写入或已结束'),
        'info',
      );
    } catch (e) {
      notify(String(e), 'warn');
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
    const { jobId } = await call('textures.release', {
      action,
      id: session.draft.id,
      draft: session.draft,
      ...options,
    });
    setReleaseJob(jobId);
    setReport('');
    try {
      for (;;) {
        const { job } = await call('job.status', { jobId });
        if (!job) throw new Error(t('textures.jobNotFound', '未找到贴图任务'));
        if (job.status === 'running') {
          await new Promise((resolve) => setTimeout(resolve, 350));
          continue;
        }
        setReport(job.artifacts?.report || '');
        if (job.status === 'cancelled') {
          throw new Error(t('textures.jobCancelled', '已取消，未写入贴图包'));
        }
        if (!job.artifacts?.package || job.status !== 'done') {
          throw new Error(job.error || t('textures.jobFailed', '贴图任务失败'));
        }
        return JSON.parse(job.artifacts.package) as TexturePackage;
      }
    } finally {
      setReleaseJob('');
    }
  }

  async function release(deploy: boolean) {
    const checkedDraft = session.draft;
    const info = await prepareRelease('check');
    if (session.draft !== checkedDraft) {
      throw new Error(t('textures.draftChangedRePreview', '工程已更改，请重新预览'));
    }
    setReview({ draft: checkedDraft, info, deploy });
  }

  async function finishRelease({ draft: checked, info, deploy }: NonNullable<typeof review>) {
    const ensureCurrent = () => {
      if (session.draft !== checked) {
        throw new Error(t('textures.draftChangedRePreview', '工程已更改，请重新预览'));
      }
    };
    ensureCurrent();
    const confirmedScope = info.reviewScope;
    if (!deploy) {
      const { path } = await call('app.pickDirectory', {});
      if (path) {
        ensureCurrent();
        await prepareRelease('export', { output: path, confirmedScope });
        notify(t('textures.exportedTo', '已导出至 {{path}}', { path: `${path}/${checked.id}` }), 'ok');
      }
      return;
    }
    await saveDraft();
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

  async function importPackageDir() {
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
    if (copy) {
      notify(t('textures.savedDisabledCopy', '已另存为停用包 · {{id}}', { id: result.id }), 'ok');
    } else {
      await syncPackage(result, !result.active);
    }
  }

  function requestSwitchDraft(action: () => void | Promise<void>, title: string) {
    if (!isDirty) {
      void action();
      return;
    }
    setConfirmState({
      title,
      description: t(
        'textures.unsavedChangesDesc',
        '当前草稿「{{name}}」有未保存的更改。继续操作将会丢弃未保存的编辑内容。',
        { name: draft.name },
      ),
      confirmLabel: t('textures.discardAndContinue', '放弃更改并继续'),
      tone: 'warn',
      onConfirm: action,
    });
  }

  function rowEdit(row: TextureFrame, p: Partial<TextureFrame>) {
    edit({ rows: session.draft.rows.map((f) => (f.id === row.id ? { ...f, ...p } : f)) });
  }

  const bound = useMemo(
    () => new Set(draft.rules.flatMap((r) => r.frames.map((f) => f.rowId || f.id))),
    [draft.rules],
  );
  const pending = useMemo(
    () => draft.rows.filter((f) => !f.excluded && !bound.has(f.id)),
    [draft.rows, bound],
  );

  const groups = useMemo(() => {
    const map = new Map<string, TextureFrame[]>();
    for (const frame of draft.rows) {
      if (!frame.condition || !frame.alias) continue;
      const key = JSON.stringify([
        frame.importId,
        frame.entry,
        frame.ini,
        frame.section,
        frame.alias.toLowerCase(),
      ]);
      if (!map.has(key)) map.set(key, []);
      map.get(key)!.push(frame);
    }
    return map;
  }, [draft.rows]);

  const group = groups.get(branchGroup);
  const available = useMemo(
    () =>
      group
        ?.filter((f) => !f.error && !bound.has(f.id) && !f.excluded)
        .sort((a, b) => (a.branch ?? 0) - (b.branch ?? 0)) ?? [],
    [group, bound],
  );

  const collisions = useMemo(
    () =>
      new Set(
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
                (['texture', 'rect'] as const).every(
                  (k) => !r[k] || !other[k] || r[k] === other[k],
                ),
            ),
          )
          .flatMap((r) => r.frames.map((f) => f.rowId || f.id)),
      ),
    [draft.rules],
  );

  const collidingRuleIds = useMemo(
    () =>
      new Set(
        draft.rules
          .filter((r) => r.frames.some((f) => collisions.has(f.rowId || f.id)))
          .map((r) => r.id),
      ),
    [draft.rules, collisions],
  );

  const rowFilterOptions = useMemo(
    () => [
      { value: 'all', label: t('textures.filter.all', '全部素材') },
      { value: 'pending', label: t('textures.filter.pending', '未绑定') },
      { value: 'bound', label: t('textures.filter.bound', '已绑定') },
      {
        value: 'conflict',
        label: t('textures.filter.conflict', '目标冲突 ({{count}})', { count: collisions.size }),
      },
      { value: 'missing', label: t('textures.filter.missing', '缺文件') },
      { value: 'unsupported', label: t('textures.filter.unsupported', '不支持') },
      { value: 'unused', label: t('textures.filter.unused', '未引用') },
      { value: 'excluded', label: t('textures.filter.excluded', '已排除') },
    ],
    [t, collisions.size],
  );

  const branchGroupOptions = useMemo(
    () => [
      { value: '', label: t('textures.filter.allGroups', '全部变体分组') },
      ...Array.from(groups, ([key, rows]) => ({
        value: key,
        label: `${rows[0].trace?.length ? `${rows[0].entry} → ` : ''}${rows[0].ini} · ${rows[0].section} · ${rows[0].alias} (${rows.length})`,
      })),
    ],
    [groups, t],
  );

  const visibleRows = useMemo(() => {
    const q = rowSearch.trim().toLowerCase();
    return (group || draft.rows).filter((f) => {
      if (
        rowFilter !== 'all' &&
        !(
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
                    : 'pending')
        )
      ) {
        return false;
      }
      if (!q) return true;
      return (
        f.name.toLowerCase().includes(q) ||
        (f.ini ?? '').toLowerCase().includes(q) ||
        (f.section ?? '').toLowerCase().includes(q) ||
        (f.alias ?? '').toLowerCase().includes(q)
      );
    });
  }, [group, draft.rows, rowFilter, rowSearch, bound, collisions]);

  const activePackages = useMemo(
    () => library.packages.filter((p) => p.active !== null),
    [library.packages],
  );
  const legacyPathPackages = useMemo(
    () => library.packages.filter((p) => p.active === null),
    [library.packages],
  );

  const canPublish = ['offline', 'connected', 'update', 'disconnected'].includes(plugin.status.state);

  return (
    <PageContainer fullHeight>
      <div className="tx-workspace">
        <PageHeader
          title={t('textures.title', '贴图工坊')}
          badge={
            <div className="tx-row" style={{ gap: 6 }}>
              <StatusPill tone="warning">{t('nav.betaBadge', '测试中')}</StatusPill>
              <StatusPill tone="neutral">{draft.name || t('textures.untitled', '未命名')}</StatusPill>
              {isDirty ? (
                <StatusPill tone="warning">{t('textures.unsaved', '未保存')}</StatusPill>
              ) : null}
              {busy ? <Spinner size="extra-small" /> : null}
            </div>
          }
          actions={
            <div className="tx-header-actions">
              {page !== 0 ? (
                <button
                  type="button"
                  className="tx-icon-toggle"
                  aria-pressed={leftRailOpen}
                  title={t('textures.toggleLeftRail', '切换左侧资源包与拾取栏')}
                  aria-label={t('textures.toggleLeftRail', '切换左侧资源包与拾取栏')}
                  onClick={() => setLeftRailOpen((v) => !v)}
                >
                  <SidebarToggleIcon size={14} />
                </button>
              ) : null}

              <div className="studio-seg-group" role="tablist" aria-label={t('textures.modeTabs', '工坊模式')}>
                {(
                  [
                    [0, t('textures.tab.resources', '游戏资源')],
                    [1, t('textures.tab.packages', '贴图模组')],
                    [2, t('textures.tab.efmi', 'EFMI 转换')],
                  ] as const
                ).map(([idx, label]) => (
                  <button
                    key={idx}
                    type="button"
                    role="tab"
                    aria-selected={page === idx}
                    className={
                      page === idx ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'
                    }
                    onClick={() => go(idx)}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <Button
                size="small"
                appearance={page !== 0 && leftTab === 'picks' && leftRailOpen ? 'primary' : 'secondary'}
                onClick={() => {
                  if (page === 0) go(1);
                  setLeftRailOpen(true);
                  switchLeftTab('picks');
                  void runTask(refresh);
                }}
              >
                {t('textures.recentPicksBtn', '最近拾取 · {{count}}', {
                  count: library.picks.length,
                })}
              </Button>

              {page !== 0 ? (
                <button
                  type="button"
                  className="tx-icon-toggle"
                  aria-pressed={rightRailOpen}
                  title={t('textures.toggleRightRail', '切换右侧素材工作单')}
                  aria-label={t('textures.toggleRightRail', '切换右侧素材工作单')}
                  onClick={() => setRightRailOpen((v) => !v)}
                >
                  <InspectorToggleIcon size={14} />
                </button>
              ) : null}
            </div>
          }
        />

        <PluginNotice plugin={plugin} />

        {(message || releaseJob || report) ? (
          <StudioCard
            tone={releaseJob ? 'info' : messageTone === 'warn' ? 'warn' : messageTone === 'ok' ? 'ok' : 'info'}
            padding="8px 12px"
          >
            <div className="tx-notice-row" role="status">
              {releaseJob ? <Spinner size="extra-small" /> : null}
              <span className="tx-notice-text">
                {message ||
                  (releaseJob
                    ? t('textures.processingRelease', '正在处理贴图包任务…')
                    : t('textures.reportReady', '贴图任务报告已生成'))}
              </span>
              <div className="tx-notice-actions">
                {releaseJob ? (
                  <Button size="small" onClick={() => void cancelReleaseJob(releaseJob)}>
                    {t('textures.cancelReleaseJob', '取消贴图任务')}
                  </Button>
                ) : null}
                {report ? (
                  <Button
                    size="small"
                    icon={<ExternalLinkIcon size={12} />}
                    onClick={() =>
                      void call('app.openPath', { path: report }).catch((e) =>
                        notify(String(e), 'warn'),
                      )
                    }
                  >
                    {t('textures.openReport', '打开贴图报告')}
                  </Button>
                ) : null}
                {message ? (
                  <Button
                    size="small"
                    appearance="subtle"
                    icon={<CloseIcon size={12} />}
                    aria-label={t('common.close', '关闭')}
                    onClick={() => {
                      setMessage('');
                      setReport('');
                    }}
                  />
                ) : null}
              </div>
            </div>
          </StudioCard>
        ) : null}

        {page === 0 ? (
          <Resources
            draft={draft}
            bind={bind}
            fail={(msg) => notify(msg, 'warn')}
            rebindingName={rebinding ? rule?.name : undefined}
            onCancelRebind={() => {
              setRebindFlag(false);
              go(1);
            }}
            append={(rules, rows) => {
              setRebindFlag(false);
              const nextIdx = session.draft.rules.length;
              edit({
                rules: [...session.draft.rules, ...rules],
                rows: [...session.draft.rows, ...rows],
              });
              focusRule(nextIdx);
              go(1);
            }}
          />
        ) : (
          <div className="tx-split">
            {/* Left Rail: Installed Packages / In-game Picks / Saved Drafts */}
            {leftRailOpen ? (
              <aside className="tx-panel tx-rail-left">
                <div className="tx-panel-head-col">
                  <div className="studio-seg-group" style={{ width: '100%' }}>
                    {(
                      [
                        ['packages', `${t('textures.rail.packages', '贴图包')} ${activePackages.length}`],
                        ['picks', `${t('textures.rail.picks', '拾取')} ${library.picks.length}`],
                        ['drafts', `${t('textures.rail.drafts', '草稿')} ${library.drafts.length}`],
                      ] as [LeftTab, string][]
                    ).map(([id, label]) => (
                      <button
                        key={id}
                        type="button"
                        style={{ flex: 1, justifyContent: 'center' }}
                        className={
                          leftTab === id ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'
                        }
                        onClick={() => switchLeftTab(id)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>

                  {leftTab === 'packages' ? (
                    <div className="tx-row" style={{ gap: 6 }}>
                      <Button
                        size="small"
                        style={{ flex: 1 }}
                        icon={<FolderIcon size={12} />}
                        onClick={() => void runTask(importPackageDir)}
                      >
                        {t('textures.importPackageDir', '导入贴图包目录')}
                      </Button>
                      <Button
                        size="small"
                        appearance="subtle"
                        icon={<RefreshIcon size={12} />}
                        title={t('common.refresh', '刷新')}
                        aria-label={t('common.refresh', '刷新')}
                        onClick={() => void runTask(refresh)}
                      />
                    </div>
                  ) : leftTab === 'picks' ? (
                    <Button
                      size="small"
                      icon={<RefreshIcon size={12} />}
                      onClick={() => void runTask(refresh)}
                    >
                      {t('textures.rereadPicks', '重新读取拾取记录')}
                    </Button>
                  ) : (
                    <Button
                      size="small"
                      appearance="primary"
                      icon={<PlusIcon size={12} />}
                      onClick={() =>
                        requestSwitchDraft(
                          () => loadDraft(emptyDraft(t('textures.defaultDraftName', '新建贴图包'))),
                          t('textures.newPackageConfirm', '新建贴图包'),
                        )
                      }
                    >
                      {t('textures.newPackage', '新建贴图包')}
                    </Button>
                  )}
                </div>

                <div className="tx-scroll">
                  <div className="tx-stack-sm">
                    {leftTab === 'packages' ? (
                      <>
                        {library.linkErrors?.map((error) => (
                          <StudioCard key={error} tone="warn" padding="7px 9px">
                            <Text size={200}>{error}</Text>
                          </StudioCard>
                        ))}

                        {legacyPathPackages.map((p) => (
                          <div key={p.path} className="tx-subcard tx-subcard-warn">
                            <div className="tx-row-between">
                              <Text weight="semibold" size={200}>
                                {t('textures.oldPathPrefix', '旧路径')} · {p.name || p.folder}
                              </Text>
                              <StatusPill tone="warning">{t('textures.legacyTag', '待迁移')}</StatusPill>
                            </div>
                            <span className="tx-mono tx-muted">{p.path}</span>
                            {p.error ? (
                              <span className="tx-error-text">
                                {t('textures.cannotMigrate', '无法迁移：{{error}}', { error: p.error })}
                              </span>
                            ) : installedPackage(p.id) ? (
                              <span className="tx-muted">
                                {t(
                                  'textures.duplicateLegacyNote',
                                  '已存在同 ID 的包，保留旧目录且不重复加载。请用「导入贴图包目录」比较或另存。',
                                )}
                              </span>
                            ) : (
                              <div className="tx-row-between">
                                <span className="tx-muted">
                                  {t('textures.migrateCopyHint', '迁移后启用副本并保留旧目录')}
                                </span>
                                <Button
                                  size="small"
                                  appearance="primary"
                                  onClick={() => void runTask(() => changePackage({ path: p.path }))}
                                >
                                  {t('textures.migrateCopyBtn', '迁移副本')}
                                </Button>
                              </div>
                            )}
                          </div>
                        ))}

                        {activePackages.length === 0 && legacyPathPackages.length === 0 ? (
                          <div className="tx-empty-state">
                            <div className="tx-empty-icon">
                              <ImageIcon size={18} />
                            </div>
                            <Text size={200} weight="semibold">
                              {t('textures.noPackagesTitle', '暂无本地贴图包')}
                            </Text>
                            <Text size={200} className="tx-muted">
                              {t(
                                'textures.noPackagesDesc',
                                '从右侧发布当前草稿，或点击上方导入已有贴图包目录。',
                              )}
                            </Text>
                          </div>
                        ) : null}

                        {activePackages.map((p) => (
                          <div key={p.path} className="tx-subcard">
                            {p.error ? (
                              <span className="tx-error-text">{p.error}</span>
                            ) : (
                              <>
                                <div className="tx-pkg-head">
                                  {p.coverPreview ? (
                                    <img
                                      className="tx-pkg-cover"
                                      src={p.coverPreview}
                                      alt={p.name}
                                    />
                                  ) : null}
                                  <div className="tx-result-info">
                                    <div className="tx-row" style={{ gap: 5 }}>
                                      <Text weight="semibold" size={200} className="tx-ellipsis">
                                        {p.name}
                                      </Text>
                                      {p.version ? (
                                        <span className="tx-muted tx-tabular">v{p.version}</span>
                                      ) : null}
                                    </div>
                                    <div className="tx-row" style={{ gap: 5, marginTop: 3 }}>
                                      <StatusPill tone={p.active ? 'success' : 'neutral'}>
                                        {p.active
                                          ? t('textures.enabled', '已启用')
                                          : t('textures.disabled', '已停用')}
                                      </StatusPill>
                                      <StatusPill tone="neutral">
                                        {t('textures.priorityShort', '优先级 {{n}}', {
                                          n: p.priority,
                                        })}
                                      </StatusPill>
                                    </div>
                                    {p.author ? (
                                      <span className="tx-muted" style={{ marginTop: 2 }}>
                                        {p.author}
                                      </span>
                                    ) : null}
                                  </div>
                                </div>

                                {p.linkedModel ? (
                                  <div className="tx-row" style={{ gap: 5 }}>
                                    <StatusPill tone="info">
                                      <LinkIcon size={10} />
                                      <span>{p.linkedModel}</span>
                                    </StatusPill>
                                  </div>
                                ) : null}

                                {p.rules.length > 0 ? (
                                  <details className="tx-pkg-details">
                                    <summary>
                                      {t('textures.pkgRulesSummary', '包含 {{count}} 个目标规则', {
                                        count: p.rules.length,
                                      })}
                                    </summary>
                                    <div className="tx-pkg-rule-list">
                                      {p.rules.map((r) => {
                                        const key = `${p.id}/${p.revision || ''}/${r.id}`;
                                        const seen = live?.observed?.[key];
                                        const status = !live?.instance
                                          ? t('textures.ruleStatus.offline', '插件未连接')
                                          : seen?.changed
                                            ? t('textures.ruleStatus.changed', '原图已变化，请重新拾取')
                                            : seen?.ambiguous
                                              ? t(
                                                  'textures.ruleStatus.ambiguous',
                                                  '同路径匹配 {{n}} 个控件，已暂停',
                                                  { n: seen.matches },
                                                )
                                              : live.active?.[key]
                                                ? t('textures.ruleStatus.active', '实际生效 {{n}} 处', {
                                                    n: live.active[key],
                                                  })
                                                : seen?.matches
                                                  ? t('textures.ruleStatus.seen', '已发现，当前未覆盖')
                                                  : t('textures.ruleStatus.waiting', '等待页面加载');
                                        return (
                                          <div key={r.id} className="tx-pkg-rule-item">
                                            <strong style={{ color: 'var(--studio-text)' }}>
                                              {r.name}
                                            </strong>{' '}
                                            ·{' '}
                                            {r.scope === 'control'
                                              ? t('textures.scopeControl', '单控件')
                                              : t('textures.scopeAllShort', '全部匹配')}{' '}
                                            · {r.files.length} · #{r.rank ?? 0}
                                            {p.active ? ` · ${status}` : ''}
                                            {p.active &&
                                              seen?.paths.map((path) => (
                                                <div key={path} className="tx-mono">
                                                  {path}
                                                </div>
                                              ))}
                                          </div>
                                        );
                                      })}
                                    </div>
                                  </details>
                                ) : null}

                                <div className="tx-row" style={{ gap: 4 }}>
                                  <Button
                                    size="small"
                                    appearance={p.active ? 'secondary' : 'primary'}
                                    onClick={() =>
                                      void runTask(async () => {
                                        if (!p.active) {
                                          return changePackage(
                                            { path: p.path },
                                            p.active === false ? p : undefined,
                                          );
                                        }
                                        await call('textures.package', { id: p.id, enabled: false });
                                        await refresh();
                                        await syncPackage(p, true);
                                      })
                                    }
                                  >
                                    {p.active
                                      ? t('textures.disable', '停用')
                                      : t('textures.enable', '启用')}
                                  </Button>
                                  <Button
                                    size="small"
                                    onClick={() =>
                                      requestSwitchDraft(
                                        () =>
                                          runTask(async () => {
                                            if (library.drafts.includes(p.id)) {
                                              loadDraft(await call('textures.load', { id: p.id }));
                                            } else {
                                              loadDraft(
                                                (await call('textures.package', {
                                                  path: p.path,
                                                  edit: true,
                                                })) as TextureDraft,
                                              );
                                            }
                                            await refresh();
                                          }),
                                        t('textures.editPackageTitle', '打开贴图包工程'),
                                      )
                                    }
                                  >
                                    {t('textures.edit', '编辑')}
                                  </Button>
                                  <Button
                                    size="small"
                                    appearance="subtle"
                                    icon={<SlidersIcon size={12} />}
                                    title={t('textures.priorityTitle', '调整包优先级')}
                                    onClick={() => setPriorityTarget(p)}
                                  >
                                    {t('textures.priority', '优先级')}
                                  </Button>
                                  <Button
                                    size="small"
                                    appearance="subtle"
                                    icon={<LinkIcon size={12} />}
                                    title={
                                      p.linkedModel
                                        ? t('textures.unlinkModelTitle', '解除模型联动')
                                        : t('textures.linkModelTitle', '关联 EFF 模型')
                                    }
                                    onClick={() => setLinkTarget(p)}
                                  >
                                    {p.linkedModel
                                      ? t('textures.unlinkShort', '解绑')
                                      : t('textures.linkShort', '联动')}
                                  </Button>
                                  <Button
                                    size="small"
                                    appearance="subtle"
                                    icon={<RefreshIcon size={12} />}
                                    disabled={!plugin.status.live?.instance}
                                    title={t('textures.hotRefreshTip', '向运行中的游戏发送热刷新')}
                                    onClick={() => void runTask(() => syncPackage(p, !p.active))}
                                  />
                                </div>
                              </>
                            )}
                          </div>
                        ))}

                        {library.legacy.length > 0 ? (
                          <div className="tx-subcard">
                            <span className="tx-field-label">
                              {t('textures.legacyPngHeading', '旧版散图 (ui_textures)')}
                            </span>
                            {library.legacy.map((name) => (
                              <span key={name} className="tx-mono tx-muted">
                                {name}
                              </span>
                            ))}
                          </div>
                        ) : null}
                      </>
                    ) : leftTab === 'picks' ? (
                      <>
                        {library.pickErrors?.map((error) => (
                          <StudioCard key={error} tone="warn" padding="7px 9px">
                            <Text size={200}>{error}</Text>
                          </StudioCard>
                        ))}

                        {library.picks.length === 0 ? (
                          <div className="tx-empty-state">
                            <div className="tx-empty-icon">
                              <SearchIcon size={18} />
                            </div>
                            <Text size={200} weight="semibold">
                              {t('textures.noPicksTitle', '暂无游戏内拾取记录')}
                            </Text>
                            <Text size={200} className="tx-muted">
                              {t(
                                'textures.noPicksDesc',
                                '在游戏内打开贴图拾取面板锁定控件后，点击「发送到 Studio」或「导出原图」。',
                              )}
                            </Text>
                          </div>
                        ) : (
                          library.picks.map((p) => (
                            <PickRecord
                              key={p.id}
                              pick={p}
                              bind={bind}
                              remove={() =>
                                void runTask(async () => {
                                  await call('textures.package', { removePick: p.id });
                                  await refresh();
                                })
                              }
                            />
                          ))
                        )}
                      </>
                    ) : (
                      <>
                        {library.drafts.length === 0 ? (
                          <div className="tx-empty-state">
                            <div className="tx-empty-icon">
                              <SaveIcon size={18} />
                            </div>
                            <Text size={200} weight="semibold">
                              {t('textures.noDraftsTitle', '暂无已保存草稿')}
                            </Text>
                            <Text size={200} className="tx-muted">
                              {t('textures.noDraftsDesc', '编辑并保存当前工程后会显示在此处。')}
                            </Text>
                          </div>
                        ) : (
                          library.drafts.map((key) => {
                            const isCurrent = key === draft.id;
                            const meta = library.draftMeta?.[key];
                            const displayName = isCurrent
                              ? draft.name
                              : meta?.name || key.slice(0, 8);
                            const rulesCount = isCurrent
                              ? draft.rules.length
                              : meta?.rulesCount;
                            const rowsCount = isCurrent ? draft.rows.length : meta?.rowsCount;
                            return (
                              <button
                                key={key}
                                type="button"
                                title={key}
                                className={
                                  isCurrent
                                    ? 'studio-rail-btn studio-rail-btn-active'
                                    : 'studio-rail-btn'
                                }
                                onClick={() => {
                                  if (isCurrent) return;
                                  requestSwitchDraft(
                                    () =>
                                      runTask(async () =>
                                        loadDraft(await call('textures.load', { id: key })),
                                      ),
                                    t('textures.switchDraftTitle', '切换草稿工程'),
                                  );
                                }}
                              >
                                <div className="tx-result-info">
                                  <span className="tx-result-name">{displayName}</span>
                                  <span className="tx-result-meta">
                                    {rulesCount !== undefined
                                      ? t('textures.draftMetaLine', '{{rules}} 目标 · {{rows}} 素材', {
                                          rules: rulesCount,
                                          rows: rowsCount ?? 0,
                                        })
                                      : key}
                                  </span>
                                </div>
                              </button>
                            );
                          })
                        )}
                      </>
                    )}
                  </div>
                </div>
              </aside>
            ) : null}

            {/* Center Stage: Package Metadata + Targets + Timeline + Action Bar */}
            <section className="tx-panel tx-pane-center">
              <div className="tx-draft-meta-bar">
                <div className="tx-field">
                  <label className="tx-field-label" htmlFor="tx-draft-name">
                    {t('textures.field.name', '贴图包名称')}
                  </label>
                  <Input
                    id="tx-draft-name"
                    size="small"
                    value={draft.name}
                    placeholder={t('textures.field.namePlaceholder', '包名')}
                    onChange={(_, data) => edit({ name: data.value })}
                  />
                </div>
                <div className="tx-field">
                  <label className="tx-field-label" htmlFor="tx-draft-author">
                    {t('textures.field.author', '作者')}
                  </label>
                  <Input
                    id="tx-draft-author"
                    size="small"
                    value={draft.author}
                    placeholder={t('textures.field.authorPlaceholder', '可选')}
                    onChange={(_, data) => edit({ author: data.value })}
                  />
                </div>
                <div className="tx-field">
                  <label className="tx-field-label" htmlFor="tx-draft-version">
                    {t('textures.version', '版本')}
                  </label>
                  <Input
                    id="tx-draft-version"
                    size="small"
                    value={draft.version}
                    onChange={(_, data) => edit({ version: data.value })}
                  />
                </div>
                <div className="tx-field">
                  <label className="tx-field-label" htmlFor="tx-draft-priority">
                    {t('textures.priority', '优先级')}
                  </label>
                  <Input
                    id="tx-draft-priority"
                    size="small"
                    type="number"
                    value={String(draft.priority)}
                    onChange={(_, data) => edit({ priority: Number(data.value) || 0 })}
                  />
                </div>
              </div>

              <div className="tx-rules-bar">
                <Button
                  size="small"
                  icon={<PlusIcon size={12} />}
                  onClick={() => {
                    setRebindFlag(false);
                    go(0);
                  }}
                >
                  {t('textures.browseResources', '浏览游戏资源')}
                </Button>

                {draft.rules.map((r, i) => (
                  <button
                    key={r.id}
                    type="button"
                    className="tx-rule-tab"
                    aria-pressed={i === index}
                    onClick={() => focusRule(i)}
                  >
                    <span>{r.name}</span>
                    <span className="tx-rule-count">{r.frames.length}</span>
                    {collidingRuleIds.has(r.id) ? (
                      <span
                        title={t('textures.targetCollision', '目标冲突')}
                        style={{
                          width: 6,
                          height: 6,
                          borderRadius: '50%',
                          background: 'var(--pill-warn-fg)',
                        }}
                      />
                    ) : null}
                  </button>
                ))}

                <div className="tx-spacer" />

                {rule ? (
                  <div className="tx-row" style={{ gap: 5, flexShrink: 0 }}>
                    <Button
                      size="small"
                      appearance="subtle"
                      onClick={() => {
                        setRebindFlag(true);
                        go(0);
                        notify(
                          t(
                            'textures.rebindNotice',
                            '选择新的目标将保留当前素材和播放设置。',
                          ),
                          'info',
                        );
                      }}
                    >
                      {t('textures.rebind', '重新绑定')}
                    </Button>
                    <Button
                      size="small"
                      appearance="subtle"
                      icon={<TrashIcon size={12} />}
                      onClick={() => {
                        edit({ rules: session.draft.rules.filter((r) => r.id !== rule.id) });
                        focusRule(0);
                      }}
                    >
                      {t('textures.deleteTarget', '删除目标')}
                    </Button>
                  </div>
                ) : null}
              </div>

              <div className="tx-scroll">
                <div className="tx-stack">
                  {page === 2 ? (
                    <MappingReview
                      key={draft.id}
                      draft={draft}
                      projects={library.drafts}
                      draftMeta={library.draftMeta}
                      apply={(binding, original) => {
                        setRebindFlag(false);
                        session.originals.set(binding.id, original);
                        const nextIdx = session.draft.rules.length;
                        edit({ rules: [...session.draft.rules, binding] });
                        focusRule(nextIdx);
                        notify(t('textures.addedUndoable', '已加入当前草稿，可随时撤销。'), 'ok');
                      }}
                    />
                  ) : null}

                  {rule ? (
                    <Timeline
                      key={rule.id}
                      draft={draft}
                      rule={rule}
                      original={session.originals.get(rule.id) || sourcePreview}
                      patch={patchRule}
                    />
                  ) : (
                    <div className="tx-empty-state" style={{ minHeight: 280 }}>
                      <div className="tx-empty-icon">
                        <ImageIcon size={20} />
                      </div>
                      <Text size={400} weight="semibold">
                        {t('textures.emptyTargetTitle', '尚未绑定替换目标')}
                      </Text>
                      <Text size={200} className="tx-muted" style={{ maxWidth: 380 }}>
                        {t(
                          'textures.emptyTargetDesc',
                          '从「游戏资源」或「最近拾取」选择一个 UI 目标即可开始编辑替换效果，也可以先在右侧导入素材并保存未绑定草稿。',
                        )}
                      </Text>
                      <div className="tx-row" style={{ marginTop: 6 }}>
                        <Button
                          appearance="primary"
                          size="small"
                          icon={<SearchIcon size={13} />}
                          onClick={() => {
                            setRebindFlag(false);
                            go(0);
                          }}
                        >
                          {t('textures.browseResources', '浏览游戏资源')}
                        </Button>
                        <Button
                          size="small"
                          onClick={() => {
                            setLeftRailOpen(true);
                            switchLeftTab('picks');
                          }}
                        >
                          {t('textures.openPicksTab', '查看最近拾取')}
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              </div>

              <div className="tx-footer-bar">
                <div className="tx-row" style={{ gap: 6 }}>
                  <Button
                    size="small"
                    appearance={isDirty ? 'secondary' : 'subtle'}
                    icon={<SaveIcon size={13} />}
                    disabled={busy}
                    onClick={() => void runTask(saveDraft)}
                  >
                    {t('textures.saveDraft', '保存草稿')}
                  </Button>
                  <Button
                    size="small"
                    appearance="subtle"
                    icon={<UndoIcon size={13} />}
                    disabled={!session.history.length}
                    title="Ctrl+Z"
                    onClick={undo}
                  >
                    {t('textures.undo', '撤销')}
                    {session.history.length > 0 ? ` (${session.history.length})` : ''}
                  </Button>
                </div>

                <div className="tx-row" style={{ gap: 6 }}>
                  <Button
                    size="small"
                    icon={<DownloadIcon size={13} />}
                    disabled={busy}
                    onClick={() => void runTask(() => release(false))}
                  >
                    {t('textures.previewExport', '预览并导出')}
                  </Button>
                  <Button
                    size="small"
                    appearance="primary"
                    icon={<UploadIcon size={13} />}
                    disabled={busy || !canPublish}
                    title={
                      !canPublish
                        ? t('textures.publishNeedsPlugin', '需先配置游戏目录并安装贴图插件才可发布到游戏')
                        : undefined
                    }
                    onClick={() => void runTask(() => release(true))}
                  >
                    {t('textures.publishToGame', '发布到游戏')}
                  </Button>
                </div>
              </div>
            </section>

            {/* Right Rail: Assets / EFMI Conversion Worksheet */}
            {rightRailOpen ? (
              <section className="tx-panel tx-rail-right">
                <div className="tx-panel-head-col">
                  <div className="tx-row-between">
                    <span className="tx-panel-title">
                      {page === 2
                        ? t('textures.efmiWorksheet', 'EFMI 转换工作单')
                        : t('textures.assetsTitle', '素材库')}
                    </span>
                    <div className="tx-row" style={{ gap: 4 }}>
                      <StatusPill tone="info">
                        {t('textures.statPending', '待定 {{n}}', {
                          n: pending.filter((r) => !r.error).length,
                        })}
                      </StatusPill>
                      <StatusPill tone="success">
                        {t('textures.statBound', '已绑 {{n}}', {
                          n: draft.rows.filter((f) => bound.has(f.id)).length,
                        })}
                      </StatusPill>
                      {pending.some((r) => r.error) ? (
                        <StatusPill tone="warning">
                          {t('textures.statUnsupported', '异常 {{n}}', {
                            n: pending.filter((r) => r.error).length,
                          })}
                        </StatusPill>
                      ) : null}
                    </div>
                  </div>

                  <div className="tx-row" style={{ gap: 6 }}>
                    <Button
                      size="small"
                      style={{ flex: 1 }}
                      icon={<PlusIcon size={12} />}
                      onClick={() => void runTask(() => pickFiles(false))}
                    >
                      {page === 2
                        ? t('textures.pickArchive', '选择压缩包')
                        : t('textures.addImages', '添加图片')}
                    </Button>
                    <Button
                      size="small"
                      style={{ flex: 1 }}
                      icon={<FolderIcon size={12} />}
                      onClick={() => void runTask(() => pickFiles(true))}
                    >
                      {t('textures.importFolder', '导入文件夹')}
                    </Button>
                  </div>

                  {draft.efmi?.length ? (
                    <Button
                      size="small"
                      appearance="secondary"
                      icon={<ConvertIcon size={12} />}
                      onClick={() =>
                        void runTask(async () => {
                          const result = await call('queue.ingest', {
                            paths: draft.efmi!,
                            targetEcosystem: 'eff',
                            deploy: false,
                          });
                          notify(
                            t('textures.addedEffQueue', '已加入 EFF 转换队列 {{count}} 项', {
                              count: result.added.length,
                            }),
                            'ok',
                          );
                        })
                      }
                    >
                      {t('textures.sendToEffQueue', '模型与材质送 EFF 转换队列')}
                    </Button>
                  ) : null}

                  <div className="tx-row" style={{ gap: 6 }}>
                    <div className="tx-search-box" style={{ flex: 1.2 }}>
                      <SearchIcon size={12} className="lib-search-icon" />
                      <input
                        value={rowSearch}
                        placeholder={t('textures.searchAssetsPlaceholder', '筛选素材或 INI…')}
                        onChange={(e) => setRowSearch(e.target.value)}
                      />
                      {rowSearch ? (
                        <button
                          type="button"
                          className="tx-search-clear"
                          onClick={() => setRowSearch('')}
                        >
                          <CloseIcon size={10} />
                        </button>
                      ) : null}
                    </div>
                    <div style={{ width: 112 }}>
                      <StudioSelect
                        ariaLabel={t('textures.filterAssets', '按状态筛选素材')}
                        value={rowFilter}
                        options={rowFilterOptions}
                        onChange={setRowFilter}
                      />
                    </div>
                  </div>

                  {groups.size > 0 ? (
                    <div className="tx-stack-sm">
                      <StudioSelect
                        ariaLabel={t('textures.variantGroup', '变体分组')}
                        value={group ? branchGroup : ''}
                        options={branchGroupOptions}
                        onChange={(val) => {
                          setBranchGroup(val);
                          setRowFilter('all');
                        }}
                      />
                      {group ? (
                        <Button
                          size="small"
                          appearance="primary"
                          disabled={!rule || !available.length || !!rule.group}
                          onClick={() =>
                            rule &&
                            patchRule({
                              frames: [...rule.frames, ...available],
                              variant: 'manual',
                              playback: 'manual',
                            })
                          }
                        >
                          {t(
                            'textures.addGroupUnbound',
                            '按源顺序加入本组未绑定项 · 手动切换 ({{count}})',
                            { count: available.length },
                          )}
                        </Button>
                      ) : null}
                    </div>
                  ) : null}
                </div>

                <div className="tx-scroll">
                  {visibleRows.length === 0 ? (
                    <div className="tx-empty-state">
                      <div className="tx-empty-icon">
                        <ImageIcon size={18} />
                      </div>
                      <Text size={200} weight="semibold">
                        {draft.rows.length === 0
                          ? t('textures.emptyAssetsTitle', '拖入或导入贴图素材')
                          : t('textures.noMatchingAssets', '当前筛选下无素材')}
                      </Text>
                      <Text size={200} className="tx-muted">
                        {draft.rows.length === 0
                          ? t(
                              'textures.emptyAssetsDesc',
                              '支持 PNG / JPG / WebP / DDS 图片或包含 EFMI 模组的目录与压缩包。',
                            )
                          : t('textures.tryResetAssetFilter', '尝试切换筛选条件或清空关键词。')}
                      </Text>
                    </div>
                  ) : (
                    <div className="tx-stack-sm">
                      {visibleRows.map((f) => {
                        const isBound = bound.has(f.id);
                        const hasCollision = collisions.has(f.id);
                        const isCover = draft.cover === f.source;
                        return (
                          <div
                            key={f.id}
                            className={
                              hasCollision
                                ? 'tx-subcard tx-subcard-warn'
                                : isBound
                                  ? 'tx-subcard tx-subcard-active'
                                  : 'tx-subcard'
                            }
                          >
                            <div className="tx-row-between">
                              <Text weight="semibold" size={200} className="tx-ellipsis" title={f.name}>
                                {f.name}
                              </Text>
                              <div className="tx-row" style={{ gap: 4 }}>
                                {hasCollision ? (
                                  <StatusPill tone="warning">
                                    {t('textures.targetCollision', '目标冲突')}
                                  </StatusPill>
                                ) : null}
                                {isBound ? (
                                  <StatusPill tone="success">
                                    {t('textures.filter.bound', '已绑定')}
                                  </StatusPill>
                                ) : f.excluded ? (
                                  <StatusPill tone="neutral">
                                    {t('textures.filter.excluded', '已排除')}
                                  </StatusPill>
                                ) : f.error ? (
                                  <StatusPill tone="error">{f.error}</StatusPill>
                                ) : null}
                              </div>
                            </div>

                            <div className="tx-muted tx-tabular">
                              {f.error ? f.error : `${f.width} × ${f.height}`}
                              {f.unreferenced ? ` · ${t('textures.filter.unused', '未引用')}` : ''}
                              {f.activeDefault ? ` · ${t('textures.defaultHit', '默认命中')}` : ''}
                            </div>

                            {f.ini || f.section || f.alias || f.condition ? (
                              <div className="tx-muted tx-mono" style={{ fontSize: 11 }}>
                                {[f.ini, f.section, f.alias, f.condition].filter(Boolean).join(' ')}
                                {f.variables?.map((name) => (
                                  <span key={name}>
                                    {' '}
                                    · {name} = {f.defaults?.[name] ?? t('textures.unknownVar', '未知变量')}
                                  </span>
                                ))}
                              </div>
                            ) : null}

                            {draft.rules.some((r) =>
                              r.frames.some((frame) => (frame.rowId || frame.id) === f.id),
                            ) ? (
                              <div className="tx-row" style={{ gap: 4 }}>
                                {draft.rules.map(
                                  (r, i) =>
                                    r.frames.some((frame) => (frame.rowId || frame.id) === f.id) && (
                                      <StatusPill
                                        key={r.id}
                                        tone="info"
                                        onClick={() => focusRule(i)}
                                      >
                                        {t('textures.locateTarget', '定位 · {{name}}', {
                                          name: r.name,
                                        })}
                                      </StatusPill>
                                    ),
                                )}
                              </div>
                            ) : null}

                            {f.excerpt ? (
                              <details className="tx-pkg-details">
                                <summary>
                                  {t('textures.viewSource', '查看来源')} · {f.ini}:{f.line}
                                </summary>
                                {f.trace?.length ? (
                                  <div className="tx-stack-sm" style={{ marginTop: 6 }}>
                                    <span className="tx-muted">
                                      {t('textures.entryPrefix', '入口')} · {f.entry}
                                    </span>
                                    <ol style={{ margin: '2px 0', paddingLeft: 18, fontSize: 11.5 }}>
                                      {f.trace.map((step, i) => (
                                        <li key={i}>{step}</li>
                                      ))}
                                    </ol>
                                  </div>
                                ) : null}
                                <pre className="tx-excerpt-pre">{f.excerpt}</pre>
                                <span className="tx-muted tx-mono" style={{ fontSize: 11 }}>
                                  {[f.resourceIni, f.resource, f.file].filter(Boolean).join(' ')}
                                </span>
                              </details>
                            ) : null}

                            <div className="tx-row" style={{ gap: 5 }}>
                              {!isBound ? (
                                <>
                                  <Button
                                    size="small"
                                    appearance="primary"
                                    disabled={!rule || !!f.error || f.excluded}
                                    onClick={() =>
                                      rule &&
                                      patchRule({
                                        frames: [...rule.frames, f],
                                        ...(f.condition && !rule.variant
                                          ? { variant: 'manual', playback: 'manual' }
                                          : {}),
                                      })
                                    }
                                  >
                                    {t('textures.addToTarget', '加入当前目标')}
                                  </Button>
                                  <Button
                                    size="small"
                                    appearance="subtle"
                                    onClick={() => rowEdit(f, { excluded: !f.excluded })}
                                  >
                                    {f.excluded
                                      ? t('textures.unexclude', '取消排除')
                                      : t('textures.exclude', '排除')}
                                  </Button>
                                </>
                              ) : null}
                              {!f.error ? (
                                <Button
                                  size="small"
                                  appearance={isCover ? 'secondary' : 'subtle'}
                                  icon={isCover ? <CheckIcon size={11} /> : undefined}
                                  onClick={() => edit({ cover: f.source })}
                                >
                                  {isCover
                                    ? t('textures.isCover', '封面')
                                    : t('textures.setAsCover', '设为封面')}
                                </Button>
                              ) : null}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              </section>
            ) : null}
          </div>
        )}
      </div>

      {incoming ? (
        <ImportReview
          info={incoming.info}
          conflicts={conflictLines(incoming.info)}
          close={(choice) => {
            setIncoming(undefined);
            if (choice !== 'cancel') {
              void runTask(() => finishImport(incoming, choice === 'copy'));
            }
          }}
        />
      ) : null}

      {review ? (
        <ReleaseReview
          {...review}
          update={!!review.info.updateReview}
          conflicts={conflictLines(review.info)}
          close={(confirmed) => {
            setReview(undefined);
            if (confirmed) void runTask(() => finishRelease(review));
          }}
        />
      ) : null}

      <ConfirmDialog state={confirmState} onClose={() => setConfirmState(null)} />

      <PriorityDialog
        open={Boolean(priorityTarget)}
        packageName={priorityTarget?.name || ''}
        initialPriority={priorityTarget?.priority ?? 0}
        onClose={() => setPriorityTarget(null)}
        onSubmit={(priority) => {
          if (!priorityTarget) return;
          void runTask(() =>
            changePackage({
              path: priorityTarget.path,
              update: true,
              priority,
            }),
          );
        }}
      />

      <LinkModelDialog
        open={Boolean(linkTarget)}
        packageName={linkTarget?.name || ''}
        linkedModel={linkTarget?.linkedModel}
        onClose={() => setLinkTarget(null)}
        onSubmit={(model) => {
          if (!linkTarget) return;
          void runTask(async () => {
            await call('textures.package', { id: linkTarget.id, model });
            await refresh();
            notify(
              model
                ? t('textures.linkedModelDone', '已关联模型 {{model}}', { model })
                : t('textures.unlinkedModelDone', '已解除模型关联'),
              'ok',
            );
          });
        }}
      />
    </PageContainer>
  );
}
