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
import type {
  EcosystemLibraryScanResult,
  EffLibraryScanResult,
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
import { withModInfo, modInfoStore, type ModInfo } from './libraryModInfo';

const LIBRARY_SCAN_CACHE = new Map<string, NormalizedLibraryScan>();

export function useLibraryController(ecosystem: EcosystemId) {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const settings = useAppStore((s) => s.settings);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const catalogChars = useAppStore((s) => s.catalogChars);
  const setCatalogChars = useAppStore((s) => s.setCatalogChars);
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
  const [sortMode, setSortMode] = useState<SortMode>('active');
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
    setNotice('');
    setError('');
    setImportOpen(false);
    refresh(false);
  }, [ecosystem, refresh, scanCacheKey]);

  useEffect(() => {
    if (catalogChars.length > 0) {
      return undefined;
    }
    let active = true;
    call('chars.list')
      .then((res) => {
        if (active && Array.isArray(res.characters)) {
          setCatalogChars(res.characters, i18n.language);
        }
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [catalogChars.length, setCatalogChars, i18n.language]);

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
  const displayCharOf = useCallback(
    (item: LibraryItem) => item.charDisplay || t('library.otherChar', '未归类'),
    [t],
  );

  const charStats = useMemo(() => {
    const map = new Map<string, { count: number; hasActive: boolean; charId: string }>();
    for (const e of entries) {
      const label = displayCharOf(e);
      const cur = map.get(label) ?? { count: 0, hasActive: false, charId: e.charId || '' };
      cur.count += 1;
      if (!cur.charId && e.charId) {
        cur.charId = e.charId;
      }
      if (e.enabled) {
        cur.hasActive = true;
      }
      map.set(label, cur);
    }
    return [...map.entries()].sort((a, b) => a[0].localeCompare(b[0], i18n.language));
  }, [entries, displayCharOf, i18n.language]);

  const scopedByCharAndQuery = useMemo(() => {
    let list = entries;
    if (charFilter) {
      list = list.filter((e) => displayCharOf(e) === charFilter);
    }
    const needle = query.trim().toLowerCase();
    if (needle) {
      list = list.filter(
        (e) =>
          e.name.toLowerCase().includes(needle) ||
          displayCharOf(e).toLowerCase().includes(needle) ||
          e.id.toLowerCase().includes(needle),
      );
    }
    return list;
  }, [entries, charFilter, query, displayCharOf]);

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
        const ch = displayCharOf(a).localeCompare(displayCharOf(b), i18n.language);
        return ch !== 0 ? ch : a.name.localeCompare(b.name, i18n.language);
      }
      if (sortMode === 'size') {
        return b.sizeMb - a.sizeMb;
      }
      if (sortMode === 'switches') {
        return b.switchCount - a.switchCount || a.name.localeCompare(b.name, i18n.language);
      }
      return a.name.localeCompare(b.name, i18n.language);
    });
    return sorted;
  }, [scopedByCharAndQuery, statusFilter, sortMode, displayCharOf, i18n.language]);

  const hasActiveFilters = Boolean(query.trim() || charFilter || statusFilter !== 'all');
  const resetFilters = () => {
    setQuery('');
    setCharFilter('');
    setCharSearch('');
    setStatusFilter('all');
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
        setScan(normalizeEffScan(res.scan));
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

  const handleConfirmDelete = async () => {
    if (!deleteTarget) {
      return;
    }
    const target = deleteTarget;
    setDeleteTarget(null);
    if (ecosystem === 'eff') {
      await runEffAction('library.delete', target);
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

  const setCoverBatchRequest = useAppStore((s) => s.setCoverBatchRequest);
  const [coverPromptOpen, setCoverPromptOpen] = useState(false);

  // BEM previews live inside the .bem package bytes, not as sibling image
  // files, so batch cover generation only applies to EFF/EFMI mod folders.
  const allCoverItems = useMemo(() => {
    if (ecosystem === 'bem') {
      return [];
    }
    return entries.map((e) => ({
      name: e.name,
      ...(ecosystem === 'eff'
        ? { folder: e.id, inMods: e.inActiveDir }
        : { path: e.path, ecosystem }),
    }));
  }, [entries, ecosystem]);

  const coverlessItems = useMemo(() => {
    if (ecosystem === 'bem') {
      return [];
    }
    return entries
      .filter((e) => !e.info?.cover && !e.preview && !e.previewFull)
      .map((e) => ({
        name: e.name,
        ...(ecosystem === 'eff'
          ? { folder: e.id, inMods: e.inActiveDir }
          : { path: e.path, ecosystem }),
      }));
  }, [entries, ecosystem]);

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
    setQuery,
    charFilter,
    setCharFilter,
    charSearch,
    setCharSearch,
    statusFilter,
    setStatusFilter,
    sortMode,
    setSortMode,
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
    refresh,
    runEffAction,
    handleToggleItem,
    handleConfirmDelete,
    handleImportEco,
    openInViewer,
    sendToConvert,
    coverlessItems,
    allCoverCount: allCoverItems.length,
    coverPromptOpen,
    setCoverPromptOpen,
    startCoverGeneration,
  };
}
