/**
 * State, RPC synchronization, filtering/sorting, and action handlers for the
 * Unified Mod Library across EFF, EFMI, and BEM ecosystems.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { useExclusivePerCharacter } from '../../components/LibraryProfileBar';
import type { EcosystemId } from '../../ecosystems/types';
import { call, onNotification } from '../../rpc/client';
import { ensureCatalogChars } from '../../rpc/events';
import type {
  EcosystemLibraryScanResult,
  EffLibraryScanResult,
  LibraryCharAssignments,
  LibraryGroup,
  LibraryTrashItem,
  ModConflictInfo,
} from '../../rpc/schema';
import { useAppStore } from '../../stores/appStore';
import {
  normalizeEcoScan,
  normalizeEffScan,
  recomputeOptimisticScan,
  type LibraryItem,
  type NormalizedLibraryScan,
  type SortMode,
  type StatusFilter,
} from './libraryTypes';
import { withModInfo, modInfoStore, infoKey, modLogicalKey, type ModInfo } from './libraryModInfo';
import {
  remapConflictsForDisplay,
  type ConflictDisplayTarget,
} from './libraryConflicts';
import {
  canEditGroups,
  normalizeGroupMemberships,
  type GroupsLoadState,
} from './libraryGroupAssign';

const LIBRARY_SCAN_CACHE = new Map<string, NormalizedLibraryScan>();

export function useLibraryController(ecosystem: EcosystemId) {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const settings = useAppStore((s) => s.settings);
  const backendState = useAppStore((s) => s.backendState);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const catalogChars = useAppStore((s) => s.catalogChars);
  const setViewerTarget = useAppStore((s) => s.setViewerTarget);
  const setPendingWorkspaceMod = useAppStore((s) => s.setPendingWorkspaceMod);
  const setPendingBemMod = useAppStore((s) => s.setPendingBemMod);
  const setActiveEcosystem = useAppStore((s) => s.setActiveEcosystem);
  const gameDir = typeof settings.game_dir === 'string' ? settings.game_dir : undefined;

  const scanCacheKey = `${ecosystem}:${gameDir ?? ''}:${i18n.language}`;
  const [scan, setScanState] = useState<NormalizedLibraryScan | null>(
    () => LIBRARY_SCAN_CACHE.get(scanCacheKey) ?? null,
  );
  const scanRequestSeq = useRef(0);
  const setScan = useCallback(
    (next: NormalizedLibraryScan | null) => {
      if (next) {
        LIBRARY_SCAN_CACHE.set(scanCacheKey, next);
      }
      setScanState(next);
    },
    [scanCacheKey],
  );
  const [scanning, setScanning] = useState(false);
  const [query, setQuery] = useState('');
  const [charFilter, setCharFilter] = useState('');
  const [charSearch, setCharSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [sortMode, setSortModeState] = useState<SortMode>(() => {
    const saved = settings.library_sort_mode;
    if (
      saved === 'active' ||
      saved === 'imported_desc' ||
      saved === 'imported_asc' ||
      saved === 'name' ||
      saved === 'size' ||
      saved === 'switches'
    ) {
      return saved;
    }
    return 'active';
  });
  const setSortMode = useCallback(
    (next: SortMode) => {
      setSortModeState(next);
      updateSettings({ library_sort_mode: next });
      void call('settings.set', { patch: { library_sort_mode: next } }).catch(() => undefined);
    },
    [updateSettings],
  );
  const [upgradeFilter, setUpgradeFilter] = useState<'none' | 'ready' | 'missing'>('none');
  const [upgradeBannerDismissed, setUpgradeBannerDismissed] = useState(false);
  const [showCharRail, setShowCharRail] = useState(true);
  const [selectedId, setSelectedId] = useState('');
  const [viewMode, setViewMode] = useState<'grid' | 'list'>(
    settings.library_view_mode === 'list' ? 'list' : 'grid',
  );
  const [pendingIds, setPendingIds] = useState<Record<string, boolean>>({});
  const [deleteTarget, setDeleteTarget] = useState<LibraryItem | null>(null);
  const [keybindTarget, setKeybindTarget] = useState<LibraryItem | null>(null);
  const [bemPresetTarget, setBemPresetTarget] = useState<LibraryItem | null>(null);
  const [lightbox, setLightbox] = useState<{ title: string; url: string } | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [importOpen, setImportOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [exclusivePerChar, setExclusivePerChar] = useExclusivePerCharacter();
  const [groups, setGroups] = useState<LibraryGroup[]>([]);
  const [groupsState, setGroupsState] = useState<GroupsLoadState>('pending');
  const [charOverrides, setCharOverrides] = useState<Record<string, string>>({});
  const [ungroupedKeys, setUngroupedKeys] = useState<string[]>([]);
  const [groupFilter, setGroupFilter] = useState('');
  const [conflictIds, setConflictIds] = useState<string[]>([]);
  const [selectMode, setSelectMode] = useState(false);
  const [checkedIds, setCheckedIds] = useState<Record<string, boolean>>({});
  const [trashItems, setTrashItems] = useState<LibraryTrashItem[]>([]);
  const [trashBusy, setTrashBusy] = useState(false);
  const [renameBusy, setRenameBusy] = useState(false);

  const refresh = useCallback(
    (force = false) => {
      const requestId = ++scanRequestSeq.current;
      const isCurrent = () => scanRequestSeq.current === requestId;
      setScanning(true);
      setError('');
      if (ecosystem === 'eff') {
        call('library.scan', force ? { force: true } : {})
          .then((result) => {
            if (isCurrent()) setScan(normalizeEffScan(result));
          })
          .catch((err) => {
            if (isCurrent()) setError(String(err));
          })
          .finally(() => {
            if (isCurrent()) setScanning(false);
          });
      } else {
        call('ecosystem.mods.scan', { ecosystem, force })
          .then((res) => {
            if (isCurrent()) setScan(normalizeEcoScan(res));
          })
          .catch((err) => {
            if (isCurrent()) setError(String(err));
          })
          .finally(() => {
            if (isCurrent()) setScanning(false);
          });
      }
    },
    [ecosystem, gameDir, setScan],
  );

  useEffect(() => {
    setScanState(LIBRARY_SCAN_CACHE.get(scanCacheKey) ?? null);
    setCharFilter('');
    setGroupFilter('');
    setConflictIds([]);
    setUpgradeFilter('none');
    setNotice('');
    setError('');
    setImportOpen(false);
    // Wait until backend bootstrap has hydrated settings.game_dir so cold start
    // issues a single library.scan instead of scanning twice.
    if (backendState !== 'ready') {
      return;
    }
    refresh(false);
  }, [backendState, ecosystem, refresh, scanCacheKey]);

  useEffect(() => {
    if (ecosystem !== 'eff' || backendState !== 'ready') {
      if (ecosystem !== 'eff') {
        setGroups([]);
        setGroupsState('ready');
      }
      return undefined;
    }
    let active = true;
    setGroupsState('pending');
    call('library.groups.list', {})
      .then((res) => {
        if (!active) return;
        setGroups(normalizeGroupMemberships(res.groups ?? []));
        const assignments = res.char_assignments;
        setCharOverrides(assignments?.overrides ?? {});
        setUngroupedKeys(assignments?.ungrouped ?? []);
        setGroupsState('ready');
      })
      .catch(() => {
        if (active) setGroupsState('error');
      });
    return () => {
      active = false;
    };
  }, [backendState, ecosystem]);

  useEffect(() => {
    if (backendState !== 'ready' || catalogChars.length > 0) {
      return;
    }
    void ensureCatalogChars(i18n.language);
  }, [backendState, catalogChars.length, i18n.language]);

  useEffect(() => {
    if (ecosystem === 'eff') {
      return onNotification('mods.changed', (payload) => {
        const data = payload as Partial<EffLibraryScanResult> | undefined;
        if (data && Array.isArray(data.entries)) {
          setScan(normalizeEffScan(data as EffLibraryScanResult));
          setScanning(false);
        } else {
          refresh(false);
        }
      });
    }
    return onNotification('ecosystem.mods.changed', (params) => {
      const p = params as
        | { ecosystem?: string; scan?: EcosystemLibraryScanResult }
        | undefined;
      if (p?.ecosystem === ecosystem && p.scan) {
        setScan(normalizeEcoScan(p.scan));
        setScanning(false);
      }
    });
  }, [ecosystem, refresh]);

  const [infos, setInfos] = useState<ModInfo[]>([]);
  useEffect(() => {
    modInfoStore().then(setInfos).catch((err) => setError(String(err)));
  }, []);
  const saveInfo = async (info: ModInfo, previousKey?: string) => {
    await modInfoStore(info, previousKey);
    setInfos(rows => [...rows.filter(row => row.key !== info.key && row.key !== previousKey), info]);
  };
  const forgetInfo = async (info: ModInfo) => {
    setInfos(rows => rows.filter(row => row.key !== info.key));
    try {
      await modInfoStore(info.key);
    } catch (err) {
      setError(String(err));
    }
  };
  const entries = useMemo(() => withModInfo(scan?.entries ?? [], infos), [scan, infos]);
  // Custom groups take precedence over the automatic character grouping: a mod
  // assigned to a custom group is shown only under that group (its row label
  // shows the group name) and disappears from its old character / 未分组 tile.
  // Deleting the group removes the membership and restores the original tile.
  const groupByKey = useMemo(() => {
    const map = new Map<string, LibraryGroup>();
    for (const group of groups) {
      for (const key of group.members) {
        if (!map.has(key)) {
          map.set(key, group);
        }
      }
    }
    return map;
  }, [groups]);
  const groupNameByKey = useMemo(() => {
    const map = new Map<string, string>();
    for (const [key, group] of groupByKey) {
      map.set(key, group.name);
    }
    return map;
  }, [groupByKey]);
  const ungroupedSet = useMemo(() => new Set(ungroupedKeys), [ungroupedKeys]);
  const charDisplayById = useMemo(() => {
    const map = new Map<string, string>();
    for (const e of entries) {
      if (e.charId && e.charDisplay) {
        map.set(e.charId, e.charDisplay);
      }
    }
    return map;
  }, [entries]);
  const otherDisplay = useMemo(
    () =>
      entries.find((e) => e.charId === 'other')?.charDisplay ||
      t('library.ungroupedGroup', '其他 / 未分组'),
    [entries, t],
  );
  const displayCharOf = useCallback(
    (item: LibraryItem) => {
      const key = modLogicalKey(item);
      const groupName = groupNameByKey.get(key);
      if (groupName) {
        return groupName;
      }
      const override = charOverrides[key];
      if (override) {
        return charDisplayById.get(override) || override;
      }
      if (ungroupedSet.has(key)) {
        return otherDisplay;
      }
      return item.charDisplay || t('library.otherChar', '未归类');
    },
    [groupNameByKey, charOverrides, charDisplayById, ungroupedSet, otherDisplay, t],
  );

  // Stable identity of the tile a mod is shown under, used to remap conflicts
  // without merging distinct backend conflicts that happen to share a label.
  const displayTargetOf = useCallback(
    (item: LibraryItem): ConflictDisplayTarget | null => {
      const key = modLogicalKey(item);
      const group = groupByKey.get(key);
      if (group) {
        return { key: `group:${group.id}`, label: group.name, groupId: group.id };
      }
      const override = charOverrides[key];
      if (override) {
        if (override === 'other') {
          return null;
        }
        const label = charDisplayById.get(override) || override;
        return { key: `char:${override}`, label, charLabel: label };
      }
      if (ungroupedSet.has(key) || item.charId === 'other') {
        return null;
      }
      const label = item.charDisplay || '';
      if (!label || label === otherDisplay) {
        return null;
      }
      return { key: `char:${item.charId || label}`, label, charLabel: label };
    },
    [groupByKey, charOverrides, charDisplayById, ungroupedSet, otherDisplay],
  );

  // The backend conflict list is keyed by the raw char_display. Custom group
  // membership (and character-assignment overrides) changes the tile shown in
  // the library, so remap conflicts to their effective targets.
  const conflicts = useMemo(
    () => remapConflictsForDisplay(scan?.conflicts, entries, displayTargetOf, otherDisplay),
    [scan?.conflicts, entries, displayTargetOf, otherDisplay],
  );

  const collator = useMemo(() => new Intl.Collator(i18n.language), [i18n.language]);

  const charStats = useMemo(() => {
    const map = new Map<string, { count: number; hasActive: boolean; charId: string }>();
    for (const e of entries) {
      const key = modLogicalKey(e);
      if (groupNameByKey.has(key)) {
        continue;
      }
      const label = displayCharOf(e);
      const effectiveCharId =
        charOverrides[key] || (ungroupedSet.has(key) ? 'other' : e.charId || '');
      const cur = map.get(label) ?? { count: 0, hasActive: false, charId: effectiveCharId };
      cur.count += 1;
      if (!cur.charId && effectiveCharId) {
        cur.charId = effectiveCharId;
      }
      if (e.enabled) {
        cur.hasActive = true;
      }
      map.set(label, cur);
    }
    return [...map.entries()].sort((a, b) => collator.compare(a[0], b[0]));
  }, [
    entries,
    displayCharOf,
    groupNameByKey,
    charOverrides,
    ungroupedSet,
    collator,
  ]);

  const groupStats = useMemo(
    () =>
      groups.map((g) => {
        const members = new Set(g.members);
        const matched = entries.filter((e) => members.has(modLogicalKey(e)));
        return {
          id: g.id,
          name: g.name,
          color: g.color,
          count: matched.length,
          hasActive: matched.some((e) => e.enabled),
        };
      }),
    [groups, entries],
  );

  const conflictIdSet = useMemo(() => new Set(conflictIds), [conflictIds]);

  const scopedByCharAndQuery = useMemo(() => {
    // A conflict whose mods were split across tiles is selected by exact mod
    // IDs so every affected mod stays visible regardless of other filters.
    if (conflictIds.length > 0) {
      return entries.filter((e) => conflictIdSet.has(e.id));
    }
    let list = entries;
    if (charFilter) {
      list = list.filter(
        (e) =>
          !groupNameByKey.has(modLogicalKey(e)) && displayCharOf(e) === charFilter,
      );
    }
    if (groupFilter) {
      const group = groups.find((g) => g.id === groupFilter);
      const members = new Set(group?.members ?? []);
      list = list.filter((e) => members.has(modLogicalKey(e)));
    }
    const needle = query.trim().toLowerCase();
    if (needle) {
      list = list.filter(
        (e) =>
          e.name.toLowerCase().includes(needle) ||
          displayCharOf(e).toLowerCase().includes(needle) ||
          e.id.toLowerCase().includes(needle) ||
          (e.note ?? '').toLowerCase().includes(needle) ||
          (e.tags ?? []).some((tag) => tag.toLowerCase().includes(needle)),
      );
    }
    if (upgradeFilter === 'ready') {
      list = list.filter(
        (e) =>
          e.ecosystem === 'eff' &&
          Boolean(e.canReconvert) &&
          ((e.missedMilestonesCount ?? 0) > 0 ||
            e.meta.export_severity === 'critical' ||
            e.meta.export_severity === 'info'),
      );
    } else if (upgradeFilter === 'missing') {
      list = list.filter(
        (e) =>
          e.ecosystem === 'eff' &&
          !e.canReconvert &&
          ((e.missedMilestonesCount ?? 0) > 0 ||
            e.meta.export_severity === 'critical' ||
            e.meta.export_severity === 'info'),
      );
    }
    return list;
  }, [
    entries,
    charFilter,
    groupFilter,
    groups,
    query,
    displayCharOf,
    groupNameByKey,
    conflictIds,
    conflictIdSet,
    upgradeFilter,
  ]);
  const statusCounts = useMemo(() => {
    let active = 0;
    for (const e of scopedByCharAndQuery) {
      if (e.enabled) {
        active++;
      }
    }
    return {
      all: scopedByCharAndQuery.length,
      active,
      archived: scopedByCharAndQuery.length - active,
    };
  }, [scopedByCharAndQuery]);

  const filtered = useMemo(() => {
    let list = scopedByCharAndQuery;
    if (statusFilter === 'active') {
      list = list.filter((e) => e.enabled);
    } else if (statusFilter === 'archived') {
      list = list.filter((e) => !e.enabled);
    }

    const sorted = [...list];
    sorted.sort((a, b) => {
      if (sortMode === 'active') {
        if (a.enabled !== b.enabled) {
          return a.enabled ? -1 : 1;
        }
        const ch = collator.compare(displayCharOf(a), displayCharOf(b));
        return ch !== 0 ? ch : collator.compare(a.name, b.name);
      }
      if (sortMode === 'imported_desc') {
        const aTs = a.importedAt ?? 0;
        const bTs = b.importedAt ?? 0;
        if (bTs !== aTs) {
          return bTs - aTs;
        }
        return collator.compare(a.name, b.name);
      }
      if (sortMode === 'imported_asc') {
        const aTs = (a.importedAt ?? 0) > 0 ? (a.importedAt ?? 0) : Number.MAX_SAFE_INTEGER;
        const bTs = (b.importedAt ?? 0) > 0 ? (b.importedAt ?? 0) : Number.MAX_SAFE_INTEGER;
        if (aTs !== bTs) {
          return aTs - bTs;
        }
        return collator.compare(a.name, b.name);
      }
      if (sortMode === 'size') {
        return b.sizeMb - a.sizeMb;
      }
      if (sortMode === 'switches') {
        return b.switchCount - a.switchCount || collator.compare(a.name, b.name);
      }
      return collator.compare(a.name, b.name);
    });
    return sorted;
  }, [scopedByCharAndQuery, statusFilter, sortMode, displayCharOf, collator]);

  const upgradableReadyItems = useMemo(
    () =>
      ecosystem === 'eff'
        ? entries.filter(
            (e) =>
              Boolean(e.canReconvert) &&
              ((e.missedMilestonesCount ?? 0) > 0 ||
                e.meta.export_severity === 'critical' ||
                e.meta.export_severity === 'info'),
          )
        : [],
    [ecosystem, entries],
  );
  const upgradableMissingItems = useMemo(
    () =>
      ecosystem === 'eff'
        ? entries.filter(
            (e) =>
              !e.canReconvert &&
              ((e.missedMilestonesCount ?? 0) > 0 ||
                e.meta.export_severity === 'critical' ||
                e.meta.export_severity === 'info'),
          )
        : [],
    [ecosystem, entries],
  );

  const hasActiveFilters = Boolean(
    query.trim() ||
      charFilter ||
      groupFilter ||
      statusFilter !== 'all' ||
      conflictIds.length > 0 ||
      upgradeFilter !== 'none',
  );
  const resetFilters = () => {
    setQuery('');
    setCharFilter('');
    setGroupFilter('');
    setCharSearch('');
    setStatusFilter('all');
    setConflictIds([]);
    setUpgradeFilter('none');
  };

  const switchViewMode = (mode: 'grid' | 'list') => {
    setViewMode(mode);
    updateSettings({ library_view_mode: mode });
    void call('settings.set', { patch: { library_view_mode: mode } }).catch(() => undefined);
  };

  const runEffAction = async (
    method: 'library.activate' | 'library.deactivate' | 'library.archive' | 'library.delete',
    item: LibraryItem,
  ) => {
    const key = item.id;
    setPendingIds((p) => ({ ...p, [key]: true }));

    if (
      scan &&
      (method === 'library.activate' ||
        method === 'library.deactivate' ||
        method === 'library.archive')
    ) {
      const nextEntries = scan.entries.map((cur) => {
        if (cur.id === item.id) {
          if (method === 'library.activate') {
            return { ...cur, enabled: true, inActiveDir: true, managed: true };
          }
          return { ...cur, enabled: false, inActiveDir: false, managed: false };
        }
        if (
          method === 'library.activate' &&
          exclusivePerChar &&
          item.charId &&
          item.charId !== 'other' &&
          cur.charId === item.charId &&
          cur.inActiveDir
        ) {
          return { ...cur, enabled: false, inActiveDir: false, managed: false };
        }
        return cur;
      });
      setScan(recomputeOptimisticScan(scan, nextEntries));
    }

    try {
      const res =
        method === 'library.activate'
          ? await call('library.activate', {
              folder: item.id,
              inMods: item.inActiveDir,
              exclusive: exclusivePerChar,
            })
          : method === 'library.delete'
            ? await call('library.delete', {
                folder: item.id,
                inMods: item.inActiveDir,
                confirm: true,
              })
            : await call(method, {
                folder: item.id,
                inMods: item.inActiveDir,
              });
      if (res?.scan && Array.isArray(res.scan.entries)) {
        setScan(normalizeEffScan(res.scan as EffLibraryScanResult));
      }
      if ('linkedTexture' in res && res.linkedTexture) {
        const link = res.linkedTexture;
        const ack = await call('textures.refresh', link);
        const status: Record<string, string> = {
          applied: '已应用', disabled: '已停用', loading: '图片加载中', waiting: '等待页面加载',
          conflict: '存在冲突', failed: '加载失败', stale: '修订已变化',
        };
        setNotice(`联动贴图 ${link.id} · ${status[ack.result] ?? '已保存，游戏未确认'}`);
      }
      if (method === 'library.delete' && item.info) await forgetInfo(item.info);
    } catch (err) {
      setError(String(err));
      refresh(true);
    } finally {
      setPendingIds((p) => {
        const next = { ...p };
        delete next[key];
        return next;
      });
    }
  };

  const handleToggleItem = async (item: LibraryItem) => {
    if (ecosystem === 'eff') {
      await runEffAction(
        item.enabled ? 'library.deactivate' : 'library.activate',
        item,
      );
      return;
    }
    const nextEnabled = !item.enabled;
    setPendingIds((p) => ({ ...p, [item.id]: true }));
    setError('');
    setNotice('');
    try {
      const res = await call('ecosystem.mods.toggle', {
        ecosystem,
        modId: item.id,
        enabled: nextEnabled,
        inActiveDir: item.inActiveDir,
        exclusive: exclusivePerChar,
      });
      if (res.scan) {
        setScan(normalizeEcoScan(res.scan));
      }
      if (res.result?.disabledPeers?.length) {
        setNotice(
          t('bem.autoDisabledPeers', '已自动停用同角色的其他 {{count}} 个 BEM 包以避免冲突', {
            count: res.result.disabledPeers.length,
          }),
        );
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setPendingIds((p) => {
        const next = { ...p };
        delete next[item.id];
        return next;
      });
    }
  };

  const handleConfirmDelete = async (permanent = false) => {
    if (!deleteTarget) {
      return;
    }
    const target = deleteTarget;
    setDeleteTarget(null);
    if (ecosystem === 'eff' || ecosystem === 'efmi') {
      setPendingIds((p) => ({ ...p, [target.id]: true }));
      setError('');
      try {
        const res =
          ecosystem === 'efmi'
            ? await call('library.delete', {
                ecosystem: 'efmi',
                modId: target.id,
                confirm: true,
                permanent,
              })
            : await call('library.delete', {
                folder: target.id,
                inMods: target.inActiveDir,
                confirm: true,
                permanent,
              });
        if (res.scan && Array.isArray(res.scan.entries)) {
          setScan(
            ecosystem === 'efmi'
              ? normalizeEcoScan(res.scan as EcosystemLibraryScanResult)
              : normalizeEffScan(res.scan as EffLibraryScanResult),
          );
        }
        if (permanent && target.info) {
          await forgetInfo(target.info);
        }
        setNotice(
          permanent
            ? t('library.deletedPermanentNotice', '已彻底删除 {{name}}', { name: target.name })
            : t('library.trashedNotice', '已将 {{name}} 移入回收站', { name: target.name }),
        );
      } catch (err) {
        setError(String(err));
        refresh(true);
      } finally {
        setPendingIds((p) => {
          const next = { ...p };
          delete next[target.id];
          return next;
        });
      }
      return;
    }
    setPendingIds((p) => ({ ...p, [target.id]: true }));
    setError('');
    try {
      const res = await call('ecosystem.mods.delete', {
        ecosystem,
        modId: target.id,
        inActiveDir: target.inActiveDir,
        confirm: true,
      });
      if (res.scan) {
        setScan(normalizeEcoScan(res.scan));
      }
      if (target.info) await forgetInfo(target.info);
    } catch (err) {
      setError(String(err));
    } finally {
      setPendingIds((p) => {
        const next = { ...p };
        delete next[target.id];
        return next;
      });
    }
  };

  const handleImportEco = async () => {
    try {
      const picked =
        ecosystem === 'bem'
          ? await call('app.pickFile', {
              title: t('bem.pickFileTitle', '选择 .bem 或 BEM 压缩包'),
              filter: 'BEM packages (*.bem;*.zip)|*.bem;*.zip|All files (*.*)|*.*',
            })
          : await call('app.pickDirectory', {
              title: t('efmi.pickFolderTitle', '选择 EFMI 模组文件夹'),
            });
      if (!picked?.path) {
        return;
      }
      setScanning(true);
      setError('');
      const res = await call('ecosystem.mods.import', {
        ecosystem,
        sourcePath: picked.path,
      });
      if (res.scan) {
        setScan(normalizeEcoScan(res.scan));
      }
      setNotice(t('library.importOk', '导入完成'));
    } catch (err) {
      setError(String(err));
    } finally {
      setScanning(false);
    }
  };

  const openInViewer = (item: LibraryItem, initialTab?: string) => {
    if (ecosystem === 'eff') {
      setViewerTarget({
        folder: item.id,
        inMods: item.inActiveDir,
        name: item.name,
        ...(initialTab ? { initialTab } : {}),
      });
    } else {
      setViewerTarget({
        path: item.path,
        name: item.name,
        ecosystem,
        ...(initialTab ? { initialTab } : {}),
      });
    }
    void navigate({ to: '/viewer' });
  };

  const handleIgnoreItem = async (item: LibraryItem) => {
    if (ecosystem !== 'eff' && ecosystem !== 'efmi') {
      return;
    }
    setPendingIds((p) => ({ ...p, [item.id]: true }));
    setError('');
    try {
      const res = await call('library.ignore', { folder: item.id, ecosystem });
      if (res.scan && Array.isArray(res.scan.entries)) {
        setScan(
          ecosystem === 'efmi'
            ? normalizeEcoScan(res.scan as EcosystemLibraryScanResult)
            : normalizeEffScan(res.scan as EffLibraryScanResult),
        );
      } else {
        refresh(true);
      }
      setNotice(t('library.ignoredNotice', '已忽略 {{name}}，不再由 Studio 管理', { name: item.name }));
    } catch (err) {
      setError(String(err));
    } finally {
      setPendingIds((p) => {
        const next = { ...p };
        delete next[item.id];
        return next;
      });
    }
  };

  const handleAddIgnorePattern = async (pattern: string) => {
    if (ecosystem !== 'eff' && ecosystem !== 'efmi') {
      return;
    }
    setError('');
    try {
      const res = await call('library.ignore', { pattern, ecosystem });
      if (res.scan && Array.isArray(res.scan.entries)) {
        setScan(
          ecosystem === 'efmi'
            ? normalizeEcoScan(res.scan as EcosystemLibraryScanResult)
            : normalizeEffScan(res.scan as EffLibraryScanResult),
        );
      } else {
        refresh(true);
      }
    } catch (err) {
      setError(String(err));
      throw err;
    }
  };

  const handleRemoveIgnorePattern = async (pattern: string) => {
    if (ecosystem !== 'eff' && ecosystem !== 'efmi') {
      return;
    }
    setError('');
    try {
      const res = await call('library.unignore', { pattern, ecosystem });
      if (res.scan && Array.isArray(res.scan.entries)) {
        setScan(
          ecosystem === 'efmi'
            ? normalizeEcoScan(res.scan as EcosystemLibraryScanResult)
            : normalizeEffScan(res.scan as EffLibraryScanResult),
        );
      } else {
        refresh(true);
      }
    } catch (err) {
      setError(String(err));
    }
  };

  const handleRenameItem = async (item: LibraryItem, newName: string) => {
    setRenameBusy(true);
    setError('');
    try {
      const res = await call('library.rename', {
        folder: item.id,
        inMods: item.inActiveDir,
        newName,
      });
      if (res.scan && Array.isArray(res.scan.entries)) {
        setScan(normalizeEffScan(res.scan));
      } else {
        refresh(true);
      }
      if (item.info && res.path && res.new !== item.id) {
        const oldKey = item.info.key;
        const newKey = infoKey({ ecosystem: 'eff', path: res.path, id: res.new });
        if (newKey !== oldKey) {
          await saveInfo({ ...item.info, key: newKey }, oldKey);
        }
      }
      if (selectedId === item.id) {
        setSelectedId(res.new);
      }
      setNotice(t('library.renamedNotice', '已重命名为 {{name}}', { name: res.new }));
    } catch (err) {
      setError(String(err));
      throw err;
    } finally {
      setRenameBusy(false);
    }
  };

  const refreshTrash = useCallback(async () => {
    if (ecosystem !== 'eff' && ecosystem !== 'efmi') {
      setTrashItems([]);
      return;
    }
    setTrashBusy(true);
    try {
      const res = await call('library.trash.list', { ecosystem });
      setTrashItems(res.items ?? []);
    } catch (err) {
      setError(String(err));
    } finally {
      setTrashBusy(false);
    }
  }, [ecosystem]);

  const handleRestoreTrash = async (id: string) => {
    if (ecosystem !== 'eff' && ecosystem !== 'efmi') {
      return;
    }
    setTrashBusy(true);
    setError('');
    try {
      const res = await call('library.restore', { id, ecosystem });
      if (res.scan && Array.isArray(res.scan.entries)) {
        setScan(
          ecosystem === 'efmi'
            ? normalizeEcoScan(res.scan as EcosystemLibraryScanResult)
            : normalizeEffScan(res.scan as EffLibraryScanResult),
        );
      }
      await refreshTrash();
      setNotice(t('library.restoredNotice', '已从回收站恢复'));
    } catch (err) {
      setError(String(err));
    } finally {
      setTrashBusy(false);
    }
  };

  const handlePurgeTrash = async (id?: string) => {
    if (ecosystem !== 'eff' && ecosystem !== 'efmi') {
      return;
    }
    setTrashBusy(true);
    setError('');
    try {
      const res = await call('library.purge', { ...(id ? { id } : {}), ecosystem });
      if (res.scan && Array.isArray(res.scan.entries)) {
        setScan(
          ecosystem === 'efmi'
            ? normalizeEcoScan(res.scan as EcosystemLibraryScanResult)
            : normalizeEffScan(res.scan as EffLibraryScanResult),
        );
      }
      await refreshTrash();
      setNotice(t('library.purgedNotice', '已从回收站彻底删除'));
    } catch (err) {
      setError(String(err));
    } finally {
      setTrashBusy(false);
    }
  };

  const handleSaveGroups = async (
    next: LibraryGroup[],
    charAssignments?: LibraryCharAssignments,
  ) => {
    if (!canEditGroups(ecosystem, groupsState)) {
      const message = t('library.groupsNotReady', '分组数据尚未载入，请稍后重试');
      setError(message);
      throw new Error(message);
    }
    setError('');
    const assignments = charAssignments ?? {
      overrides: charOverrides,
      ungrouped: ungroupedKeys,
    };
    try {
      const res = await call('library.groups.save', {
        groups: next,
        char_assignments: assignments,
        ecosystem: 'eff',
      });
      const saved = res.groups ?? next;
      setGroups(saved);
      const savedChar = res.char_assignments ?? assignments;
      setCharOverrides(savedChar.overrides ?? {});
      setUngroupedKeys(savedChar.ungrouped ?? []);
      if (groupFilter && !saved.some((g) => g.id === groupFilter)) {
        setGroupFilter('');
      }
    } catch (err) {
      setError(String(err));
      throw err;
    }
  };

  const toggleChecked = (id: string) => {
    setCheckedIds((prev) => {
      const next = { ...prev };
      if (next[id]) {
        delete next[id];
      } else {
        next[id] = true;
      }
      return next;
    });
  };

  const clearChecked = () => setCheckedIds({});

  const selectAllFiltered = useCallback(() => {
    const next: Record<string, boolean> = {};
    for (const item of filtered) {
      next[item.id] = true;
    }
    setCheckedIds(next);
  }, [filtered]);

  const handleBatchAction = async (
    action: 'activate' | 'deactivate' | 'archive' | 'trash' | 'delete',
    items: LibraryItem[],
  ) => {
    if (!items.length) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      const res = await call('library.batchAction', {
        ecosystem,
        action,
        confirm: action === 'trash' || action === 'delete',
        exclusive: exclusivePerChar,
        items: items.map((it) =>
          ecosystem === 'eff'
            ? { folder: it.id, inMods: it.inActiveDir }
            : { modId: it.id, id: it.id },
        ),
      });
      if (res.scan && Array.isArray(res.scan.entries)) {
        setScan(
          ecosystem === 'eff'
            ? normalizeEffScan(res.scan as EffLibraryScanResult)
            : normalizeEcoScan(res.scan as EcosystemLibraryScanResult),
        );
      } else {
        refresh(true);
      }
      if (action === 'trash' || action === 'delete') {
        clearChecked();
        void refreshTrash();
      }
      const okCount = res.succeeded?.length ?? 0;
      const errCount = res.errors?.length ?? 0;
      setNotice(
        errCount > 0
          ? t('library.batchDoneWithErrors', '已完成 {{ok}} 项，{{err}} 项失败', {
              ok: okCount,
              err: errCount,
            })
          : t('library.batchDone', '已批量处理 {{count}} 个模组', { count: okCount }),
      );
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleReconvertItems = async (
    items: LibraryItem[],
    overrideSourcePath?: string,
    autoStart = false,
  ) => {
    if (!items.length) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      const res = await call('library.reconvert', {
        items: items.map((it) => ({
          folder: it.id,
          inMods: it.inActiveDir,
          ...(overrideSourcePath ? { overrideSourcePath } : {}),
        })),
        autoStart,
      });
      const addedCount = res.added?.length ?? 0;
      const skippedCount = res.skipped?.length ?? 0;
      if (addedCount > 0) {
        setNotice(
          t('library.reconvertQueued', '已将 {{count}} 个模组加入转换队列', {
            count: addedCount,
          }),
        );
        void navigate({ to: '/queue' });
      } else if (skippedCount > 0) {
        setError(
          t('library.reconvertSkipped', '未能加入队列：{{count}} 个模组缺少原 EFMI 来源', {
            count: skippedCount,
          }),
        );
      } else {
        setNotice(t('library.reconvertAlreadyQueued', '这些模组已在转换队列中'));
        void navigate({ to: '/queue' });
      }
    } catch (err) {
      setError(String(err));
      throw err;
    } finally {
      setBusy(false);
    }
  };

  const selectChar = (name: string) => {
    setConflictIds([]);
    setGroupFilter('');
    setCharFilter(name);
  };

  const selectGroup = (groupId: string) => {
    setConflictIds([]);
    setCharFilter('');
    setGroupFilter((cur) => (cur === groupId ? '' : groupId));
  };

  const selectConflict = (conflict: ModConflictInfo) => {
    setQuery('');
    setCharFilter('');
    setGroupFilter('');
    setStatusFilter('all');
    setConflictIds([]);
    if (conflict.groupId && groups.some((g) => g.id === conflict.groupId)) {
      setGroupFilter(conflict.groupId);
      return;
    }
    if (conflict.charLabel) {
      setCharFilter(conflict.charLabel);
      return;
    }
    const ids = conflict.mods ?? [];
    if (ids.length > 0) {
      setConflictIds(ids);
    } else if (conflict.character) {
      setCharFilter(conflict.character);
    }
  };

  const setCoverBatchRequest = useAppStore((s) => s.setCoverBatchRequest);
  const [coverPromptOpen, setCoverPromptOpen] = useState(false);

  // BEM previews live inside the .bem package bytes, not as sibling image
  // files, so batch cover generation only applies to EFF/EFMI mod folders.
  const toCoverItem = useCallback(
    (e: LibraryItem) => ({
      name: e.name,
      ...(ecosystem === 'eff'
        ? { folder: e.id, inMods: e.inActiveDir }
        : { path: e.path, ecosystem }),
    }),
    [ecosystem],
  );

  const allCoverItems = useMemo(() => {
    if (ecosystem === 'bem') {
      return [];
    }
    return entries.map(toCoverItem);
  }, [entries, ecosystem, toCoverItem]);

  const coverlessItems = useMemo(() => {
    if (ecosystem === 'bem') {
      return [];
    }
    return entries
      .filter((e) => !e.info?.cover && !e.preview && !e.previewFull)
      .map(toCoverItem);
  }, [entries, ecosystem, toCoverItem]);

  const startCoverForItems = useCallback(
    (items: LibraryItem[]) => {
      if (!items.length) {
        return;
      }
      setCoverBatchRequest({
        items: items.map(toCoverItem),
        returnTo: ecosystem === 'efmi' ? '/eco/efmi/library' : '/library',
        nonce: Date.now(),
      });
      setCoverPromptOpen(false);
      void navigate({ to: '/viewer' });
    },
    [ecosystem, navigate, setCoverBatchRequest, toCoverItem],
  );

  const startCoverGeneration = useCallback(
    (mode: 'missing' | 'all' = 'missing') => {
      const targetItems = mode === 'all' ? allCoverItems : coverlessItems;
      if (!targetItems.length) {
        return;
      }
      setCoverBatchRequest({
        items: targetItems,
        returnTo: ecosystem === 'efmi' ? '/eco/efmi/library' : '/library',
        nonce: Date.now(),
      });
      setCoverPromptOpen(false);
      void navigate({ to: '/viewer' });
    },
    [allCoverItems, coverlessItems, ecosystem, navigate, setCoverBatchRequest],
  );

  const startCoverForItem = useCallback(
    (item: LibraryItem) => {
      startCoverForItems([item]);
    },
    [startCoverForItems],
  );

  const startCoverForSelected = useCallback(() => {
    const items = entries.filter((e) => checkedIds[e.id]);
    if (items.length) {
      startCoverForItems(items);
    }
  }, [entries, checkedIds, startCoverForItems]);

  const sendToConvert = (item: LibraryItem, targetEco: 'eff' | 'bem') => {
    if (targetEco === 'bem') {
      setPendingBemMod(item.path);
      setActiveEcosystem('bem');
      void navigate({ to: '/eco/bem/convert' });
    } else {
      setPendingWorkspaceMod(item.path);
      setActiveEcosystem('eff');
      void navigate({ to: '/workspace' });
    }
  };

  return {
    scan,
    saveInfo,
    setScan,
    catalogChars,
    scanning,
    entries,
    filtered,
    charStats,
    statusCounts,
    query,
    setQuery: (next: string) => {
      setConflictIds([]);
      setQuery(next);
    },
    charFilter,
    setCharFilter,
    selectChar,
    groupFilter,
    selectGroup,
    setGroupFilter,
    groups,
    groupsState,
    groupsReady: canEditGroups(ecosystem, groupsState),
    groupStats,
    handleSaveGroups,
    charOverrides,
    ungroupedKeys,
    charSearch,
    setCharSearch,
    statusFilter,
    setStatusFilter: (next: StatusFilter) => {
      setConflictIds([]);
      setStatusFilter(next);
    },
    sortMode,
    setSortMode,
    upgradeFilter,
    setUpgradeFilter,
    upgradeBannerDismissed,
    setUpgradeBannerDismissed,
    upgradableReadyItems,
    upgradableMissingItems,
    showCharRail,
    setShowCharRail,
    selectedId,
    setSelectedId,
    viewMode,
    switchViewMode,
    pendingIds,
    deleteTarget,
    setDeleteTarget,
    keybindTarget,
    setKeybindTarget,
    bemPresetTarget,
    setBemPresetTarget,
    lightbox,
    setLightbox,
    error,
    setError,
    notice,
    setNotice,
    importOpen,
    setImportOpen,
    busy,
    setBusy,
    exclusivePerChar,
    setExclusivePerChar,
    hasActiveFilters,
    resetFilters,
    displayCharOf,
    conflicts,
    conflictIds,
    clearConflictFilter: () => setConflictIds([]),
    selectConflict,
    refresh,
    runEffAction,
    handleToggleItem,
    handleConfirmDelete,
    handleIgnoreItem,
    handleAddIgnorePattern,
    handleRemoveIgnorePattern,
    handleRenameItem,
    renameBusy,
    trashItems,
    trashBusy,
    refreshTrash,
    handleRestoreTrash,
    handlePurgeTrash,
    selectMode,
    setSelectMode,
    checkedIds,
    toggleChecked,
    clearChecked,
    selectAllFiltered,
    handleBatchAction,
    handleReconvertItems,
    handleImportEco,
    openInViewer,
    sendToConvert,
    coverlessItems,
    allCoverCount: allCoverItems.length,
    coverPromptOpen,
    setCoverPromptOpen,
    startCoverGeneration,
    startCoverForItem,
    startCoverForSelected,
    ignoredFolders: scan?.ignoredFolders ?? [],
  };
}
