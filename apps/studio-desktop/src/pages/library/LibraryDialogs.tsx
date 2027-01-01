/**
 * Dialogs for the Unified Mod Library: delete/trash confirmation, recycle bin,
 * ignore list, folder rename, custom groups, and cover lightbox.
 */
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Dialog,
  DialogActions,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Input,
  Spinner,
} from '@fluentui/react-components';
import type { EcosystemId } from '../../ecosystems/types';
import type { LibraryCharAssignments, LibraryGroup, LibraryTrashItem } from '../../rpc/schema';
import { normalizeGroupMemberships, type GroupAssignTarget } from './libraryGroupAssign';
import { modLogicalKey } from './libraryModInfo';
import type { LibraryItem } from './libraryTypes';

export interface LibraryDeleteDialogProps {
  ecosystem: EcosystemId;
  target: LibraryItem | null;
  onCancel: () => void;
  onConfirm: (permanent: boolean) => void;
}

export function LibraryDeleteDialog({
  ecosystem,
  target,
  onCancel,
  onConfirm,
}: LibraryDeleteDialogProps) {
  const { t } = useTranslation();
  const [stage, setStage] = useState<'trash' | 'permanent'>('trash');
  useEffect(() => {
    setStage('trash');
  }, [target]);
  const trashable = ecosystem === 'eff' || ecosystem === 'efmi';
  const permanent = !trashable || stage === 'permanent';
  return (
    <Dialog
      open={target != null}
      onOpenChange={(_ev, d) => {
        if (!d.open) {
          onCancel();
        }
      }}
    >
      <DialogSurface>
        <DialogBody>
          <DialogTitle>
            {trashable && stage === 'trash'
              ? t('library.trashTitle', '移入回收站')
              : t('library.deleteTitle', '删除模组')}
          </DialogTitle>
          <DialogContent>
            {trashable ? (
              stage === 'trash' ? (
                <>
                  {t(
                    'library.trashConfirm',
                    '将把该模组文件夹移入 Studio 回收站（work/archive/trash/library），之后可以恢复。',
                  )}
                  <br />
                  <strong>{target?.name}</strong>
                </>
              ) : (
                <>
                  {t('library.deleteConfirm', '彻底删除该模组文件夹？此操作无法撤销。')}
                  <br />
                  <strong>{target?.name}</strong>
                </>
              )
            ) : (
              t('library.deleteConfirmBody', '将永久删除 {{name}}，此操作不可撤销。', {
                name: target?.name ?? '',
              })
            )}
          </DialogContent>
          <DialogActions>
            {trashable && stage === 'permanent' ? (
              <Button appearance="secondary" onClick={() => setStage('trash')}>
                {t('common.back', '返回')}
              </Button>
            ) : (
              <Button appearance="secondary" onClick={onCancel}>
                {t('common.cancel', '取消')}
              </Button>
            )}
            {trashable && stage === 'trash' ? (
              <Button appearance="secondary" onClick={() => setStage('permanent')}>
                {t('library.deletePermanent', '彻底删除')}
              </Button>
            ) : null}
            <Button appearance="primary" onClick={() => onConfirm(permanent)}>
              {trashable && stage === 'trash'
                ? t('library.moveToTrash', '移入回收站')
                : t('library.deleteTitle', '删除模组')}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export interface LibraryTrashDialogProps {
  open: boolean;
  items: LibraryTrashItem[];
  busy: boolean;
  onClose: () => void;
  onRefresh: () => void;
  onRestore: (id: string) => void;
  onPurge: (id?: string) => void;
}

export function LibraryTrashDialog({
  open,
  items,
  busy,
  onClose,
  onRefresh,
  onRestore,
  onPurge,
}: LibraryTrashDialogProps) {
  const { t } = useTranslation();
  const onRefreshRef = useRef(onRefresh);
  onRefreshRef.current = onRefresh;
  useEffect(() => {
    if (open) {
      onRefreshRef.current();
    }
  }, [open]);
  return (
    <Dialog
      open={open}
      onOpenChange={(_ev, d) => {
        if (!d.open) {
          onClose();
        }
      }}
    >
      <DialogSurface style={{ maxWidth: 620 }}>
        <DialogBody>
          <DialogTitle>{t('library.trashDialogTitle', '回收站')}</DialogTitle>
          <DialogContent>
            {items.length === 0 ? (
              <div style={{ color: 'var(--studio-text-muted)', padding: '18px 0' }}>
                {t('library.trashEmpty', '回收站为空')}
              </div>
            ) : (
              <div
                style={{
                  display: 'grid',
                  gap: 8,
                  maxHeight: '50vh',
                  overflowY: 'auto',
                  paddingRight: 6,
                }}
              >
                {items.map((item) => (
                  <div
                    key={item.id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 10,
                      padding: '8px 10px',
                      border: '1px solid var(--studio-border)',
                      borderRadius: 8,
                    }}
                  >
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        {item.folder_name}
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--studio-text-muted)' }}>
                        {[
                          item.char_display,
                          typeof item.size_mb === 'number' ? `${item.size_mb.toFixed(1)} MB` : '',
                          item.deleted_at_iso ||
                            (item.deleted_at
                              ? new Date(item.deleted_at * 1000).toLocaleString()
                              : ''),
                        ]
                          .filter(Boolean)
                          .join(' · ')}
                      </div>
                    </div>
                    <Button
                      size="small"
                      disabled={busy || item.available === false}
                      onClick={() => onRestore(item.id)}
                    >
                      {t('library.restore', '恢复')}
                    </Button>
                    <Button size="small" disabled={busy} onClick={() => onPurge(item.id)}>
                      {t('library.purge', '彻底删除')}
                    </Button>
                  </div>
                ))}
              </div>
            )}
          </DialogContent>
          <DialogActions>
            {items.length > 0 ? (
              <Button
                appearance="secondary"
                disabled={busy}
                onClick={() => onPurge(undefined)}
              >
                {t('library.purgeAll', '清空回收站')}
              </Button>
            ) : null}
            <Button onClick={onClose}>{t('common.close', '关闭')}</Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export interface LibraryIgnoreDialogProps {
  open: boolean;
  patterns: string[];
  onClose: () => void;
  onAdd: (pattern: string) => Promise<void>;
  onRemove: (pattern: string) => Promise<void>;
}

export function LibraryIgnoreDialog({
  open,
  patterns,
  onClose,
  onAdd,
  onRemove,
}: LibraryIgnoreDialogProps) {
  const { t } = useTranslation();
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (open) {
      setValue('');
      setError('');
    }
  }, [open]);
  const submit = async () => {
    const pattern = value.trim();
    if (!pattern) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      await onAdd(pattern);
      setValue('');
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      open={open}
      onOpenChange={(_ev, d) => {
        if (!d.open) {
          onClose();
        }
      }}
    >
      <DialogSurface style={{ maxWidth: 520 }}>
        <DialogBody>
          <DialogTitle>{t('library.ignoreDialogTitle', '忽略名单（不再管理）')}</DialogTitle>
          <DialogContent style={{ display: 'grid', gap: 12 }}>
            <div style={{ fontSize: 12.5, color: 'var(--studio-text-muted)' }}>
              {t(
                'library.ignoreDialogHint',
                '命中以下名称或通配符（* / ?）的文件夹不会出现在模组库中，也不会被激活、归档、重命名或删除。',
              )}
            </div>
            <div style={{ display: 'flex', gap: 8 }}>
              <Input
                style={{ flex: 1, minWidth: 0 }}
                value={value}
                placeholder={t('library.ignorePatternPlaceholder', '文件夹名或通配符，例如 Tool*')}
                disabled={busy}
                onChange={(_, d) => setValue(d.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    void submit();
                  }
                }}
              />
              <Button appearance="primary" disabled={busy || !value.trim()} onClick={() => void submit()}>
                {t('common.add', '添加')}
              </Button>
            </div>
            {error ? <div style={{ color: 'var(--colorPaletteRedForeground1)', fontSize: 12 }}>{error}</div> : null}
            <div style={{ display: 'grid', gap: 6, maxHeight: '40vh', overflow: 'auto' }}>
              {patterns.length === 0 ? (
                <div style={{ color: 'var(--studio-text-muted)', fontSize: 12.5 }}>
                  {t('library.ignoreEmpty', '当前没有忽略规则')}
                </div>
              ) : (
                patterns.map((pattern) => (
                  <div
                    key={pattern}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 8,
                      padding: '5px 9px',
                      border: '1px solid var(--studio-border)',
                      borderRadius: 7,
                    }}
                  >
                    <code style={{ flex: 1, fontSize: 12.5 }}>{pattern}</code>
                    <Button
                      size="small"
                      appearance="subtle"
                      disabled={busy}
                      onClick={() => void onRemove(pattern)}
                    >
                      {t('common.remove', '移除')}
                    </Button>
                  </div>
                ))
              )}
            </div>
          </DialogContent>
          <DialogActions>
            <Button onClick={onClose}>{t('common.close', '关闭')}</Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export interface LibraryRenameDialogProps {
  target: LibraryItem | null;
  busy: boolean;
  onClose: () => void;
  onRename: (newName: string) => Promise<void>;
}

export function LibraryRenameDialog({
  target,
  busy,
  onClose,
  onRename,
}: LibraryRenameDialogProps) {
  const { t } = useTranslation();
  const [name, setName] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    setName(target?.id ?? '');
    setError('');
  }, [target]);
  const clean = name.trim();
  const invalid =
    !clean ||
    clean === target?.id ||
    clean.startsWith('.') ||
    clean.endsWith('.') ||
    clean.endsWith(' ') ||
    /[<>:"/\\|?*]/.test(clean);
  const submit = async () => {
    if (invalid || !target) {
      return;
    }
    setError('');
    try {
      await onRename(clean);
      onClose();
    } catch (err) {
      setError(String(err));
    }
  };
  return (
    <Dialog
      open={target != null}
      onOpenChange={(_ev, d) => {
        if (!d.open && !busy) {
          onClose();
        }
      }}
    >
      <DialogSurface style={{ maxWidth: 480 }}>
        <DialogBody>
          <DialogTitle>{t('library.renameTitle', '重命名文件夹')}</DialogTitle>
          <DialogContent style={{ display: 'grid', gap: 12 }}>
            <div style={{ fontSize: 12.5, color: 'var(--studio-text-muted)' }}>
              {t('library.renameHint', '只修改磁盘上的模组文件夹名；显示名称仍由「编辑模组信息」管理。')}
            </div>
            <Input
              value={name}
              disabled={busy}
              autoFocus
              onChange={(_, d) => setName(d.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  void submit();
                }
              }}
            />
            {target && clean && !invalid ? (
              <div style={{ fontSize: 12, color: 'var(--studio-text-muted)', wordBreak: 'break-all' }}>
                {t('library.renameTargetPreview', '新目录：{{path}}', {
                  path: target.path.replace(/[^/\\]+$/, clean),
                })}
              </div>
            ) : null}
            {error ? <div style={{ color: 'var(--colorPaletteRedForeground1)', fontSize: 12 }}>{error}</div> : null}
          </DialogContent>
          <DialogActions>
            <Button disabled={busy} onClick={onClose}>
              {t('common.cancel', '取消')}
            </Button>
            <Button appearance="primary" disabled={busy || invalid} onClick={() => void submit()}>
              {busy ? <Spinner size="extra-tiny" /> : t('common.save', '保存')}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export interface LibraryNewGroupDialogProps {
  open: boolean;
  onClose: () => void;
  onCreate: (name: string) => Promise<void>;
}

export function LibraryNewGroupDialog({ open, onClose, onCreate }: LibraryNewGroupDialogProps) {
  const { t } = useTranslation();
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (open) {
      setName('');
      setError('');
    }
  }, [open]);
  const submit = async () => {
    const clean = name.trim();
    if (!clean) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      await onCreate(clean);
      onClose();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      open={open}
      onOpenChange={(_ev, d) => {
        if (!d.open && !busy) {
          onClose();
        }
      }}
    >
      <DialogSurface style={{ maxWidth: 420 }}>
        <DialogBody>
          <DialogTitle>{t('library.newGroup', '新建分组')}</DialogTitle>
          <DialogContent style={{ display: 'grid', gap: 10 }}>
            <div style={{ fontSize: 12.5, color: 'var(--studio-text-muted)' }}>
              {t('library.newGroupHint', '请输入新分组名称')}
            </div>
            <Input
              autoFocus
              value={name}
              disabled={busy}
              placeholder={t('library.newGroupPlaceholder', '请输入新分组名称')}
              onChange={(_, d) => setName(d.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  void submit();
                }
              }}
            />
            {error ? (
              <div style={{ color: 'var(--colorPaletteRedForeground1)', fontSize: 12 }}>{error}</div>
            ) : null}
          </DialogContent>
          <DialogActions>
            <Button disabled={busy} onClick={onClose}>
              {t('common.cancel', '取消')}
            </Button>
            <Button appearance="primary" disabled={busy || !name.trim()} onClick={() => void submit()}>
              {busy ? <Spinner size="extra-tiny" /> : t('library.newGroupCreate', '创建')}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export interface LibraryGroupsDialogProps {
  open: boolean;
  groups: LibraryGroup[];
  mods?: LibraryItem[];
  charAssignments?: LibraryCharAssignments;
  target?: LibraryItem | null;
  targetKey?: string;
  onClose: () => void;
  onSave: (groups: LibraryGroup[], charAssignments: LibraryCharAssignments) => Promise<void>;
}

export function LibraryGroupsDialog({
  open,
  groups,
  mods = [],
  charAssignments,
  target,
  targetKey,
  onClose,
  onSave,
}: LibraryGroupsDialogProps) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<LibraryGroup[]>([]);
  const [draftChar, setDraftChar] = useState<LibraryCharAssignments>({
    overrides: {},
    ungrouped: [],
  });
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [expandedCharId, setExpandedCharId] = useState<string | null>(null);
  const [memberSearch, setMemberSearch] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const charOverridesIn = charAssignments?.overrides;
  const ungroupedIn = charAssignments?.ungrouped;
  useEffect(() => {
    if (open) {
      // Older saves may contain the same mod in several groups; keep the first
      // owner so the editor cannot keep propagating multi-group membership.
      setDraft(normalizeGroupMemberships(groups));
      setDraftChar({
        overrides: { ...(charOverridesIn ?? {}) },
        ungrouped: [...(ungroupedIn ?? [])],
      });
      setExpandedId(null);
      setExpandedCharId(null);
      setMemberSearch('');
      setError('');
    }
  }, [open, groups, charOverridesIn, ungroupedIn]);

  const customAssigned = new Set<string>();
  const customGroupNameByKey = new Map<string, string>();
  for (const g of draft) {
    for (const m of g.members) {
      customAssigned.add(m);
      customGroupNameByKey.set(m, g.name);
    }
  }
  const ungroupedDraftSet = new Set(draftChar.ungrouped);
  const effectiveCharId = (item: LibraryItem): string | null => {
    const key = modLogicalKey(item);
    if (customAssigned.has(key)) return null;
    const override = draftChar.overrides[key];
    if (override) return override;
    if (ungroupedDraftSet.has(key)) return 'other';
    return item.charId || 'other';
  };

  const charDisplayById = new Map<string, string>();
  for (const m of mods) {
    if (m.charId && m.charDisplay && !charDisplayById.has(m.charId)) {
      charDisplayById.set(m.charId, m.charDisplay);
    }
  }
  const charGroupCounts = new Map<string, number>();
  for (const m of mods) {
    const eff = effectiveCharId(m);
    if (eff && eff !== 'other') {
      charGroupCounts.set(eff, (charGroupCounts.get(eff) ?? 0) + 1);
    }
  }
  const charGroups = [...charDisplayById.entries()]
    .filter(([charId]) => charId !== 'other')
    .map(([charId, charDisplay]) => ({
      charId,
      charDisplay,
      count: charGroupCounts.get(charId) ?? 0,
    }))
    .sort((a, b) => a.charDisplay.localeCompare(b.charDisplay));

  const toggleCustomMember = (groupId: string, key: string) => {
    setDraft((prev) => {
      const target = prev.find((g) => g.id === groupId);
      const has = target?.members.includes(key) ?? false;
      if (has) {
        return prev.map((g) =>
          g.id === groupId
            ? { ...g, members: g.members.filter((m) => m !== key) }
            : g,
        );
      }
      // A mod can belong to at most one custom group: move it out of any
      // other custom group before adding it here.
      return prev.map((g) => {
        if (g.id === groupId) {
          return { ...g, members: [...g.members.filter((m) => m !== key), key] };
        }
        return g.members.includes(key)
          ? { ...g, members: g.members.filter((m) => m !== key) }
          : g;
      });
    });
    // Entering or leaving a custom group resets explicit character overrides
    // so leaving returns the mod to its original automatic character group.
    setDraftChar((prev) => {
      const overrides = { ...prev.overrides };
      delete overrides[key];
      return {
        overrides,
        ungrouped: prev.ungrouped.filter((k) => k !== key),
      };
    });
  };

  const toggleCharMember = (charId: string, item: LibraryItem) => {
    const key = modLogicalKey(item);
    const inCustom = customAssigned.has(key);
    if (inCustom) {
      // Checking a mod that currently lives in a custom group moves it back
      // into this character group (remove it from its custom group first).
      setDraft((prev) =>
        prev.map((g) =>
          g.members.includes(key)
            ? { ...g, members: g.members.filter((m) => m !== key) }
            : g,
        ),
      );
    }
    const isMember = effectiveCharId(item) === charId;
    setDraftChar((prev) => {
      const overrides = { ...prev.overrides };
      const ungrouped = new Set(prev.ungrouped);
      if (isMember) {
        delete overrides[key];
        ungrouped.add(key);
      } else {
        overrides[key] = charId;
        ungrouped.delete(key);
      }
      return { overrides, ungrouped: [...ungrouped] };
    });
  };

  const save = async () => {
    const cleaned = normalizeGroupMemberships(
      draft.map((g) => ({ ...g, name: g.name.trim() })).filter((g) => g.name),
    );
    const customKeys = new Set(cleaned.flatMap((g) => g.members));
    const assignments: LibraryCharAssignments = {
      overrides: Object.fromEntries(
        Object.entries(draftChar.overrides).filter(([key]) => !customKeys.has(key)),
      ),
      ungrouped: draftChar.ungrouped.filter((key) => !customKeys.has(key)),
    };
    setBusy(true);
    setError('');
    try {
      await onSave(cleaned, assignments);
      onClose();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const q = memberSearch.trim().toLowerCase();
  const assignedElsewhere = customAssigned;

  return (
    <Dialog
      open={open}
      onOpenChange={(_ev, d) => {
        if (!d.open && !busy) {
          onClose();
        }
      }}
    >
      <DialogSurface style={{ maxWidth: 660 }}>
        <DialogBody>
          <DialogTitle>
            {target
              ? t('library.groupsAssignTitle', '模组分组：{{name}}', { name: target.name })
              : t('library.manageGroups', '管理分组')}
          </DialogTitle>
          <DialogContent style={{ display: 'grid', gap: 12, maxHeight: '72vh', overflow: 'auto' }}>
            {!targetKey ? (
              <div style={{ display: 'grid', gap: 6 }}>
                <div style={{ fontWeight: 600, fontSize: 12.5 }}>
                  {t('library.charGroupsSection', '角色分组')}
                </div>
                <div style={{ fontSize: 11.5, color: 'var(--studio-text-muted)' }}>
                  {t(
                    'library.charGroupsHint',
                    '勾选未分组的模组移入角色分组；取消勾选则移出到「未分组」。',
                  )}
                </div>
                {charGroups.length === 0 ? (
                  <div style={{ color: 'var(--studio-text-muted)', fontSize: 12.5 }}>
                    {t('library.charGroupsEmpty', '暂无角色分组')}
                  </div>
                ) : (
                  <div style={{ display: 'grid', gap: 8 }}>
                    {charGroups.map((cg) => (
                      <div
                        key={cg.charId}
                        style={{
                          display: 'grid',
                          gap: 8,
                          padding: '6px 9px',
                          border: '1px solid var(--studio-border)',
                          borderRadius: 8,
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span
                            style={{
                              flex: 1,
                              minWidth: 0,
                              fontWeight: 600,
                              fontSize: 12.5,
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                            }}
                          >
                            {cg.charDisplay}
                          </span>
                          <span style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>
                            {t('library.groupMemberCount', '{{count}} 个模组', { count: cg.count })}
                          </span>
                          <Button
                            size="small"
                            disabled={busy}
                            onClick={() => {
                              setMemberSearch('');
                              setExpandedCharId((cur) => (cur === cg.charId ? null : cg.charId));
                            }}
                          >
                            {t('library.groupMembers', '成员')}
                          </Button>
                        </div>
                        {expandedCharId === cg.charId ? (
                          <div
                            style={{
                              display: 'grid',
                              gap: 6,
                              padding: '6px 8px',
                              borderTop: '1px solid var(--studio-border)',
                            }}
                          >
                            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                              <span style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>
                                {t(
                                  'library.charMembersHint',
                                  '勾选未分组模组移入此角色分组；取消勾选移出到「未分组」。',
                                )}
                              </span>
                              <Input
                                size="small"
                                style={{ flex: 1, minWidth: 0 }}
                                value={memberSearch}
                                placeholder={t('library.groupMemberSearch', '搜索模组…')}
                                disabled={busy}
                                onChange={(_, d) => setMemberSearch(d.value)}
                              />
                            </div>
                            {(() => {
                              const candidates = mods.filter((m) => {
                                const key = modLogicalKey(m);
                                const inCustom = customAssigned.has(key);
                                const eff = effectiveCharId(m);
                                // Custom-group members are still this character's
                                // mods: keep them searchable here and show where
                                // they currently live (e.g. 自定义分组-katsu).
                                const matchesChar =
                                  eff === cg.charId ||
                                  eff === 'other' ||
                                  (inCustom && m.charId === cg.charId);
                                if (!matchesChar) return false;
                                const currentGroup = inCustom
                                  ? t('library.currentGroupCustom', '自定义分组-{{name}}', {
                                      name: customGroupNameByKey.get(key) ?? '',
                                    })
                                  : m.charDisplay;
                                if (
                                  q &&
                                  !`${m.name} ${m.charDisplay} ${currentGroup}`
                                    .toLowerCase()
                                    .includes(q)
                                ) {
                                  return false;
                                }
                                return true;
                              });
                              if (candidates.length === 0) {
                                return (
                                  <div style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>
                                    {t('library.groupMembersEmpty', '暂无可移入的未分组模组')}
                                  </div>
                                );
                              }
                              return (
                                <div style={{ display: 'grid', gap: 2, maxHeight: 200, overflow: 'auto' }}>
                                  {candidates.map((m) => {
                                    const key = modLogicalKey(m);
                                    const inCustom = customAssigned.has(key);
                                    const checked = effectiveCharId(m) === cg.charId;
                                    const currentGroup = inCustom
                                      ? t('library.currentGroupCustom', '自定义分组-{{name}}', {
                                          name: customGroupNameByKey.get(key) ?? '',
                                        })
                                      : m.charDisplay;
                                    return (
                                      <label
                                        key={`char-${cg.charId}:${m.ecosystem}:${m.id}:${m.inActiveDir ? 'mods' : 'library'}`}
                                        style={{
                                          display: 'flex',
                                          alignItems: 'center',
                                          gap: 6,
                                          fontSize: 12,
                                          padding: '2px 4px',
                                        }}
                                      >
                                        <input
                                          type="checkbox"
                                          checked={checked}
                                          onChange={() => toggleCharMember(cg.charId, m)}
                                        />
                                        <span
                                          style={{
                                            flex: 1,
                                            minWidth: 0,
                                            overflow: 'hidden',
                                            textOverflow: 'ellipsis',
                                          }}
                                        >
                                          {m.name}
                                        </span>
                                        <span style={{ color: 'var(--studio-text-muted)' }}>
                                          {currentGroup}
                                        </span>
                                      </label>
                                    );
                                  })}
                                </div>
                              );
                            })()}
                          </div>
                        ) : null}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : null}
            <div style={{ display: 'grid', gap: 6 }}>
              <div style={{ fontWeight: 600, fontSize: 12.5 }}>
                {t('library.customGroups', '自定义分组')}
              </div>
              {draft.length === 0 ? (
                <div style={{ color: 'var(--studio-text-muted)', fontSize: 12.5 }}>
                  {t('library.groupsEmpty', '还没有自定义分组')}
                </div>
              ) : (
                <div style={{ display: 'grid', gap: 8, maxHeight: 320, overflow: 'auto' }}>
                  {draft.map((group) => (
                    <div
                      key={group.id}
                      style={{
                        display: 'grid',
                        gap: 8,
                        padding: '6px 9px',
                        border: '1px solid var(--studio-border)',
                        borderRadius: 8,
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <Input
                          style={{ flex: 1, minWidth: 0 }}
                          value={group.name}
                          disabled={busy}
                          onChange={(_, d) =>
                            setDraft((prev) =>
                              prev.map((g) => (g.id === group.id ? { ...g, name: d.value } : g)),
                            )
                          }
                        />
                        {targetKey ? (
                          <label style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 12 }}>
                            <input
                              type="checkbox"
                              checked={group.members.includes(targetKey)}
                              onChange={() => toggleCustomMember(group.id, targetKey)}
                            />
                            {t('library.groupInclude', '包含此模组')}
                          </label>
                        ) : (
                          <>
                            <span style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>
                              {t('library.groupMemberCount', '{{count}} 个模组', {
                                count: group.members.length,
                              })}
                            </span>
                            <Button
                              size="small"
                              disabled={busy}
                              onClick={() => {
                                setMemberSearch('');
                                setExpandedId((cur) => (cur === group.id ? null : group.id));
                              }}
                            >
                              {t('library.groupMembers', '成员')}
                            </Button>
                          </>
                        )}
                        <Button
                          size="small"
                          appearance="subtle"
                          disabled={busy}
                          onClick={() => {
                            setDraft((prev) => prev.filter((g) => g.id !== group.id));
                            if (expandedId === group.id) setExpandedId(null);
                          }}
                        >
                          {t('library.deleteGroup', '删除分组')}
                        </Button>
                      </div>
                      {!targetKey && expandedId === group.id ? (
                        <div
                          style={{
                            display: 'grid',
                            gap: 6,
                            padding: '6px 8px',
                            borderTop: '1px solid var(--studio-border)',
                          }}
                        >
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <span style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>
                              {t('library.groupMembersHint', '勾选未分组的模组移入此分组')}
                            </span>
                            <Input
                              size="small"
                              style={{ flex: 1, minWidth: 0 }}
                              value={memberSearch}
                              placeholder={t('library.groupMemberSearch', '搜索模组…')}
                              disabled={busy}
                              onChange={(_, d) => setMemberSearch(d.value)}
                            />
                          </div>
                          {(() => {
                            const candidates = mods.filter((m) => {
                              const key = modLogicalKey(m);
                              const inGroup = group.members.includes(key);
                              if (!inGroup && assignedElsewhere.has(key)) return false;
                              if (q && !`${m.name} ${m.charDisplay}`.toLowerCase().includes(q)) {
                                return false;
                              }
                              return true;
                            });
                            if (candidates.length === 0) {
                              return (
                                <div style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>
                                  {t('library.groupMembersEmpty', '暂无可移入的未分组模组')}
                                </div>
                              );
                            }
                            return (
                              <div style={{ display: 'grid', gap: 2, maxHeight: 220, overflow: 'auto' }}>
                                {candidates.map((m) => {
                                  const key = modLogicalKey(m);
                                  const checked = group.members.includes(key);
                                  return (
                                    <label
                                      key={`${m.ecosystem}:${m.id}:${m.inActiveDir ? 'mods' : 'library'}`}
                                      style={{
                                        display: 'flex',
                                        alignItems: 'center',
                                        gap: 6,
                                        fontSize: 12,
                                        padding: '2px 4px',
                                      }}
                                    >
                                      <input
                                        type="checkbox"
                                        checked={checked}
                                        onChange={() => toggleCustomMember(group.id, key)}
                                      />
                                      <span
                                        style={{
                                          flex: 1,
                                          minWidth: 0,
                                          overflow: 'hidden',
                                          textOverflow: 'ellipsis',
                                        }}
                                      >
                                        {m.name}
                                      </span>
                                      <span style={{ color: 'var(--studio-text-muted)' }}>
                                        {m.charDisplay}
                                      </span>
                                    </label>
                                  );
                                })}
                              </div>
                            );
                          })()}
                        </div>
                      ) : null}
                    </div>
                  ))}
                </div>
              )}
            </div>
            {error ? (
              <div style={{ color: 'var(--colorPaletteRedForeground1)', fontSize: 12 }}>{error}</div>
            ) : null}
          </DialogContent>
          <DialogActions>
            <Button disabled={busy} onClick={onClose}>
              {t('common.cancel', '取消')}
            </Button>
            <Button appearance="primary" disabled={busy} onClick={() => void save()}>
              {busy ? <Spinner size="extra-tiny" /> : t('common.save', '保存')}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export interface LibraryAssignGroupDialogProps {
  open: boolean;
  items: LibraryItem[];
  groups: LibraryGroup[];
  mods: LibraryItem[];
  currentLabelOf: (item: LibraryItem) => string;
  onClose: () => void;
  onAssign: (target: GroupAssignTarget) => Promise<void>;
}

/**
 * Single-choice "assign to a group" dialog for one or many selected mods.
 *
 * Candidates are character groups and custom groups. Assigning to a custom
 * group removes the mods from any other custom group; assigning to a character
 * group clears custom-group membership and sets a character override.
 */
export function LibraryAssignGroupDialog({
  open,
  items,
  groups,
  mods,
  currentLabelOf,
  onClose,
  onAssign,
}: LibraryAssignGroupDialogProps) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (open) {
      setSelected('');
      setError('');
      setBusy(false);
    }
  }, [open, items]);

  const charDisplayById = new Map<string, string>();
  for (const m of mods) {
    if (m.charId && m.charId !== 'other' && m.charDisplay && !charDisplayById.has(m.charId)) {
      charDisplayById.set(m.charId, m.charDisplay);
    }
  }
  const charChoices = [...charDisplayById.entries()]
    .map(([id, label]) => ({ value: `char:${id}`, kind: 'char' as const, id, label }))
    .sort((a, b) => a.label.localeCompare(b.label));
  const customChoices = groups.map((g) => ({
    value: `custom:${g.id}`,
    kind: 'custom' as const,
    id: g.id,
    label: g.name,
  }));
  const currentLabel = items.length === 1 ? currentLabelOf(items[0]) : '';

  const submit = async () => {
    const picked =
      charChoices.find((c) => c.value === selected) ??
      customChoices.find((c) => c.value === selected);
    if (!picked) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      await onAssign({ kind: picked.kind, id: picked.id, label: picked.label });
      onClose();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const optionLabel = (value: string, label: string) => (
    <label
      style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5, padding: '3px 4px' }}
    >
      <input
        type="radio"
        name="library-assign-group"
        checked={selected === value}
        disabled={busy}
        onChange={() => setSelected(value)}
      />
      <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>
        {label}
      </span>
      {items.length === 1 && label === currentLabel ? (
        <span style={{ color: 'var(--studio-text-muted)', fontSize: 11.5 }}>
          {t('library.assignGroupCurrent', '当前分组')}
        </span>
      ) : null}
    </label>
  );

  return (
    <Dialog open={open} onOpenChange={(_ev, d) => !d.open && !busy && onClose()}>
      <DialogSurface style={{ maxWidth: 520 }}>
        <DialogBody>
          <DialogTitle>
            {items.length > 1
              ? t('library.assignGroupTitleMany', '批量分组（{{count}} 个模组）', {
                  count: items.length,
                })
              : items.length === 1
                ? t('library.assignGroupTitle', '分组到…：{{name}}', { name: items[0].name })
                : t('library.assignGroupTitle', '分组到…')}
          </DialogTitle>
          <DialogContent style={{ display: 'grid', gap: 10 }}>
            <div style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>
              {t('library.assignGroupHint', '选择一个分组，所选的 {{count}} 个模组将移入该分组。', {
                count: items.length,
              })}
            </div>
            {currentLabel ? (
              <div style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>
                {t('library.assignGroupCurrentLabel', '当前分组：{{name}}', {
                  name: currentLabel,
                })}
              </div>
            ) : null}
            <div style={{ display: 'grid', gap: 2 }}>
              <div style={{ fontWeight: 600, fontSize: 12.5 }}>
                {t('library.charGroupsSection', '角色分组')}
              </div>
              {charChoices.length === 0 ? (
                <div style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>
                  {t('library.charGroupsEmpty', '暂无角色分组')}
                </div>
              ) : (
                charChoices.map((c) => <div key={c.value}>{optionLabel(c.value, c.label)}</div>)
              )}
            </div>
            <div style={{ display: 'grid', gap: 2 }}>
              <div style={{ fontWeight: 600, fontSize: 12.5 }}>
                {t('library.customGroups', '自定义分组')}
              </div>
              {customChoices.length === 0 ? (
                <div style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>
                  {t('library.groupsEmpty', '还没有自定义分组')}
                </div>
              ) : (
                customChoices.map((c) => <div key={c.value}>{optionLabel(c.value, c.label)}</div>)
              )}
            </div>
            {error ? (
              <div style={{ color: 'var(--colorPaletteRedForeground1)', fontSize: 12 }}>{error}</div>
            ) : null}
          </DialogContent>
          <DialogActions>
            <Button disabled={busy} onClick={onClose}>
              {t('common.cancel', '取消')}
            </Button>
            <Button appearance="primary" disabled={busy || !selected} onClick={() => void submit()}>
              {busy ? <Spinner size="extra-tiny" /> : t('common.confirm', '确定')}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export interface LibraryLightboxDialogProps {
  lightbox: { title: string; url: string } | null;
  onClose: () => void;
}

export function LibraryLightboxDialog({ lightbox, onClose }: LibraryLightboxDialogProps) {
  const { t } = useTranslation();
  return (
    <Dialog
      open={lightbox != null}
      onOpenChange={(_ev, d) => {
        if (!d.open) {
          onClose();
        }
      }}
    >
      <DialogSurface style={{ maxWidth: 880, width: '90vw' }}>
        <DialogBody>
          <DialogTitle>{lightbox?.title}</DialogTitle>
          <DialogContent style={{ textAlign: 'center' }}>
            {lightbox ? (
              <img
                src={lightbox.url}
                alt={lightbox.title}
                style={{ maxWidth: '100%', maxHeight: '72vh', borderRadius: 10 }}
              />
            ) : null}
          </DialogContent>
          <DialogActions>
            <Button onClick={onClose}>{t('common.close', '关闭')}</Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export interface LibraryCoverBatchDialogProps {
  open: boolean;
  count: number;
  totalCount: number;
  onCancel: () => void;
  onConfirm: (mode: 'missing' | 'all') => void;
}

export function LibraryCoverBatchDialog({
  open,
  count,
  totalCount,
  onCancel,
  onConfirm,
}: LibraryCoverBatchDialogProps) {
  const { t } = useTranslation();
  const hasMissing = count > 0;
  return (
    <Dialog
      open={open}
      onOpenChange={(_ev, d) => {
        if (!d.open) {
          onCancel();
        }
      }}
    >
      <DialogSurface>
        <DialogBody>
          <DialogTitle>{t('library.coverBatchTitle', '批量生成封面')}</DialogTitle>
          <DialogContent>
            {hasMissing
              ? t(
                  'library.coverBatchDesc',
                  '将跳转到 3D 查看器，为 {{count}} 个无封面模组逐个渲染并以静止姿势截取 4:3 封面，写入各自模组目录的 preview.jpg。每个模组约需 5-15 秒，期间可随时取消。',
                  { count },
                )
              : t(
                  'library.coverBatchAllDesc',
                  '当前所有模组均已有封面。是否跳转到 3D 查看器，重新截取全部 {{total}} 个模组的 4:3 封面并覆盖 preview.jpg？',
                  { total: totalCount },
                )}
          </DialogContent>
          <DialogActions>
            <Button appearance="secondary" onClick={onCancel}>
              {t('common.cancel', '取消')}
            </Button>
            {hasMissing && totalCount > count ? (
              <Button appearance="secondary" onClick={() => onConfirm('all')}>
                {t('library.coverBatchRegenAll', '重截全部 ({{total}})', { total: totalCount })}
              </Button>
            ) : null}
            <Button appearance="primary" onClick={() => onConfirm(hasMissing ? 'missing' : 'all')}>
              {hasMissing
                ? t('library.coverBatchStart', '开始生成')
                : t('library.coverBatchRegenStart', '重新截取全部')}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}
