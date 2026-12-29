/**
 * Unified Mod Library page across EFF, EFMI, and BEM ecosystems.
 *
 * Full-viewport split workspace with collapsible character rail, segmented
 * status filter, inline search, sort selector, ResizeObserver-backed
 * virtualized Grid / List views, click-to-zoom lightbox, Mod Profiles,
 * EFF keybinds + texture optimization + stale-export badges, EFMI one-click
 * conversion handoff, and BEM 1.1/1.5 option/driver editors.
 */
import { memo, type ReactNode, useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { useVirtualizer } from '@tanstack/react-virtual';
import {
  Button,
  Dialog,
  DialogActions,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Spinner,
  Text,
} from '@fluentui/react-components';
import {
  CameraIcon,
  CloseIcon,
  ConvertIcon,
  FolderIcon,
  ImageIcon,
  LibraryIcon,
  PlusIcon,
  RefreshIcon,
  SlidersIcon,
  TrashIcon,
} from '../../components/Icons';
import { LibraryProfileBar } from '../../components/LibraryProfileBar';
import {
  PageContainer,
  PageHeader,
  PillToggle,
  StatusPill,
  StudioCard,
} from '../../components/StudioPrimitives';
import type { EcosystemId } from '../../ecosystems/types';
import { call } from '../../rpc/client';
import { getEnabledEcosystems, useAppStore } from '../../stores/appStore';
import { BemModOptionsDialog } from './BemModOptionsDialog';
import { EffHeaderActions, EffImportCard } from './EffModActions';
import { KeybindEditor } from './KeybindEditor';
import { TextureLinkButton } from './TextureLinkButton';
import './library.css';
import { LibraryCoverBatchDialog, LibraryDeleteDialog, LibraryGroupsDialog, LibraryIgnoreDialog, LibraryLightboxDialog, LibraryNewGroupDialog, LibraryRenameDialog, LibraryTrashDialog, LibraryAssignGroupDialog } from './LibraryDialogs';
import type { GroupAssignTarget } from './libraryGroupAssign';
import { applyGroupAssignment } from './libraryGroupAssign';
import { ModInfoDialog } from './ModInfoDialog';
import { LibraryGridCard } from './LibraryGridCard';
import { LibraryListRow } from './LibraryListRow';
import { LibraryCharRail, LibraryToolbar } from './LibraryToolbar';
import type { EcosystemLibraryScanResult, EffLibraryScanResult } from '../../rpc/schema';
import { modLogicalKey } from './libraryModInfo';
import { normalizeEcoScan, normalizeEffScan, openLocalPath, type LibraryItem } from './libraryTypes';
import { useLibraryController } from './useLibraryController';

export type { EffModEntry as ModEntry } from '../../rpc/schema';

const GRID_GAP = 12;
const CARD_TARGET_WIDTH = 208;
const CARD_BODY_HEIGHT = 118;
const GRID_ROW_PADDING = 14;
const LIST_ROW_HEIGHT = 58;

// The same folder name can exist in both mods/ and mod_library/, so item.id
// (folder_name) is not unique across the unified list. Include the location
// and path so React never sees duplicated keys after a filter switch.
function modRowKey(item: LibraryItem): string {
  return [item.ecosystem, item.id, item.inActiveDir ? 'mods' : 'library', item.path].join('|');
}

type RowRenderer = (row: { index: number; start: number }) => ReactNode;

// The renderer changes with page state, but stays stable during viewport-only updates.
const VisibleRow = memo(function VisibleRow({ index, start, render }: {
  index: number;
  start: number;
  render: RowRenderer;
}) {
  return render({ index, start });
});

function VirtualRows<T>({ rows, rowHeight, scrollElement, itemKey, overscan, children }: {
  rows: T[];
  rowHeight: number;
  scrollElement: HTMLDivElement | null;
  itemKey?: (item: T) => string;
  overscan: number;
  children: RowRenderer;
}) {
  const getItemKey = useCallback((index: number) => {
    const item = rows[index];
    return item && itemKey ? itemKey(item) : index;
  }, [rows, itemKey]);
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollElement,
    estimateSize: () => rowHeight,
    overscan,
    getItemKey,
  });

  useEffect(() => {
    virtualizer.measure();
  }, [rows, rowHeight, virtualizer]);

  return (
    <div style={{ height: virtualizer.getTotalSize(), position: 'relative' }}>
      {virtualizer.getVirtualItems().map(({ key, index, start }) => (
        <VisibleRow key={key} index={index} start={start} render={children} />
      ))}
    </div>
  );
}

export function LibraryPage({
  ecosystem = 'eff',
}: {
  ecosystem?: EcosystemId;
} = {}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const settings = useAppStore((s) => s.settings);
  const enabledEcosystems = useMemo(() => getEnabledEcosystems(settings), [settings]);
  const ctl = useLibraryController(ecosystem);
  const [editing, setEditing] = useState<LibraryItem | null>(null);
  const [renameTarget, setRenameTarget] = useState<LibraryItem | null>(null);
  const [trashOpen, setTrashOpen] = useState(false);
  const [ignoreOpen, setIgnoreOpen] = useState(false);
  const [groupsDialog, setGroupsDialog] = useState<{ open: boolean; target: LibraryItem | null }>({
    open: false,
    target: null,
  });
  const [assignDialog, setAssignDialog] = useState<{ open: boolean; items: LibraryItem[] }>({
    open: false,
    items: [],
  });
  const [newGroupOpen, setNewGroupOpen] = useState(false);
  const [batchTrashConfirmOpen, setBatchTrashConfirmOpen] = useState(false);
  const [manageOpen, setManageOpen] = useState(false);
  useEffect(() => {
    if (!manageOpen) return undefined;
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') setManageOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [manageOpen]);
  const selectedItems = useMemo(
    () => ctl.entries.filter((e) => ctl.checkedIds[e.id]),
    [ctl.entries, ctl.checkedIds],
  );
  const selectedCount = selectedItems.length;
  const selectedUpgradable = useMemo(
    () =>
      ecosystem === 'eff'
        ? selectedItems.filter(
            (e) =>
              Boolean(e.canReconvert) &&
              ((e.missedMilestonesCount ?? 0) > 0 ||
                e.meta.export_severity === 'critical' ||
                e.meta.export_severity === 'info'),
          )
        : [],
    [ecosystem, selectedItems],
  );
  const showImportDateOnCard =
    ctl.sortMode === 'imported_desc' || ctl.sortMode === 'imported_asc';
  const manageBadgeCount =
    (ecosystem !== 'bem' ? ctl.coverlessItems.length : 0) +
    (ecosystem === 'eff' || ecosystem === 'efmi' ? ctl.trashItems.length : 0);
  const activeGroupName = ctl.groupFilter
    ? ctl.groups.find((g) => g.id === ctl.groupFilter)?.name ?? ''
    : '';
  const conflictLabels = useMemo(
    () => [
      ...new Set(Object.values(ctl.conflicts?.byCharacter ?? {}).map((c) => c.character)),
    ],
    [ctl.conflicts],
  );

  const switchEcosystem = (eco: EcosystemId) => {
    const dest =
      eco === 'efmi' ? '/eco/efmi/library' : eco === 'bem' ? '/eco/bem/library' : '/library';
    void navigate({ to: dest });
  };

  const runEfmiBatch = async () => {
    ctl.setBusy(true);
    try {
      const result = await call('library.efmiBatch', { dir: ctl.scan?.dir });
      if (result.added?.length) {
        ctl.setNotice(
          t('library.batchAdded', '已入队 {{count}} 个模组', { count: result.added.length }),
        );
        void navigate({ to: '/queue' });
      } else {
        ctl.setNotice(t('library.batchNone', '没有找到可转换的 EFMI 模组'));
      }
    } catch (err) {
      ctl.setError(String(err));
    } finally {
      ctl.setBusy(false);
    }
  };

  const handleAssignGroup = async (target: GroupAssignTarget) => {
    const items = assignDialog.items;
    if (ecosystem !== 'eff' || !ctl.groupsReady || !items.length) {
      return;
    }
    const result = applyGroupAssignment(items, target, ctl.groups, {
      overrides: ctl.charOverrides,
      ungrouped: ctl.ungroupedKeys,
    });
    await ctl.handleSaveGroups(result.groups, result.charAssignments);
    ctl.setNotice(
      t('library.assignGroupAssigned', '已将 {{count}} 个模组分组到 {{name}}', {
        count: items.length,
        name: target.label,
      }),
    );
  };

  const [gridEl, setGridEl] = useState<HTMLDivElement | null>(null);
  const [listEl, setListEl] = useState<HTMLDivElement | null>(null);
  const [gridLayout, setGridLayout] = useState({ columns: 4, coverHeight: 168 });

  useEffect(() => {
    if (!gridEl || ctl.viewMode !== 'grid') {
      return undefined;
    }
    const measure = () => {
      const width = Math.max(320, gridEl.clientWidth - 6);
      const nextCols = Math.max(
        2,
        Math.floor((width + GRID_GAP) / (CARD_TARGET_WIDTH + GRID_GAP)),
      );
      const cardW = (width - GRID_GAP * (nextCols - 1)) / nextCols;
      const nextCoverH = Math.round(Math.max(150, Math.min(206, cardW * 0.76)));
      setGridLayout((prev) =>
        prev.columns === nextCols && prev.coverHeight === nextCoverH
          ? prev
          : { columns: nextCols, coverHeight: nextCoverH },
      );
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(gridEl);
    return () => observer.disconnect();
  }, [gridEl, ctl.viewMode]);

  const { columns, coverHeight } = gridLayout;
  const rowHeight = coverHeight + CARD_BODY_HEIGHT + GRID_ROW_PADDING;

  const rows = useMemo(() => {
    const result: LibraryItem[][] = [];
    for (let i = 0; i < ctl.filtered.length; i += columns) {
      result.push(ctl.filtered.slice(i, i + columns));
    }
    return result;
  }, [ctl.filtered, columns]);

  // Reset the list anchor when a filter replaces the measured rows.
  useEffect(() => {
    if (listEl) listEl.scrollTop = 0;
  }, [ctl.filtered, listEl]);

  const pageTitle =
    ecosystem === 'efmi'
      ? t('nav.efmiLibrary', 'EFMI 模组管理')
      : ecosystem === 'bem'
        ? t('nav.bemLibrary', 'BEM 模组库')
        : t('nav.library');

  if (ecosystem === 'eff' && ctl.error.includes('game directory is not configured')) {
    return (
      <PageContainer>
        <PageHeader title={pageTitle} />
        <StudioCard tone="warn" padding="18px">
          <Text size={300}>
            {t(
              'library.noGameDir',
              'Game directory is not configured. Set it in the dependencies page or settings.',
            )}
          </Text>
          <div style={{ marginTop: 12 }}>
            <Button appearance="primary" onClick={() => void navigate({ to: '/deps' })}>
              {t('home.goDeps')}
            </Button>
          </div>
        </StudioCard>
      </PageContainer>
    );
  }

  const scanDir = ctl.scan?.dir;

  const activeFilterBadge = activeGroupName ? (
    <StatusPill tone="accent" onClick={() => ctl.selectGroup(ctl.groupFilter)}>
      {activeGroupName} ×
    </StatusPill>
  ) : ctl.charFilter ? (
    <StatusPill tone="accent" onClick={() => ctl.selectChar('')}>
      {ctl.charFilter} ×
    </StatusPill>
  ) : ctl.conflictIds.length > 0 ? (
    <StatusPill tone="warning" onClick={ctl.clearConflictFilter}>
      {t('library.conflictFilter', '冲突模组')} ×
    </StatusPill>
  ) : ctl.upgradeFilter !== 'none' ? (
    <StatusPill tone="info" onClick={() => ctl.setUpgradeFilter('none')}>
      {ctl.upgradeFilter === 'ready'
        ? t('library.upgradeFilterReady', '可升级模组')
        : t('library.upgradeFilterMissing', '缺少原 EFMI')}{' '}
      ×
    </StatusPill>
  ) : null;

  const activeModIds = useMemo(
    () => ctl.entries.filter((e) => e.enabled).map((e) => e.id),
    [ctl.entries],
  );

  const profileControl = (
    <LibraryProfileBar
      ecosystem={ecosystem}
      conflicts={ctl.conflicts}
      exclusive={ctl.exclusivePerChar}
      onChangeExclusive={ctl.setExclusivePerChar}
      hideExclusive
      activeModIds={activeModIds}
      onApplied={(nextScan) => {
        if (
          nextScan &&
          typeof nextScan === 'object' &&
          Array.isArray((nextScan as { entries?: unknown }).entries)
        ) {
          ctl.setScan(
            ecosystem === 'eff'
              ? normalizeEffScan(nextScan as EffLibraryScanResult)
              : normalizeEcoScan(nextScan as EcosystemLibraryScanResult),
          );
        } else {
          ctl.refresh(true);
        }
      }}
      onSelectConflict={ctl.selectConflict}
    />
  );

  const toolsCapsule = (
    <>
      {ecosystem === 'eff' ? (
        <EffHeaderActions
          busy={ctl.busy}
          scanLoaded={ctl.scan != null}
          onLibraryChanged={() => ctl.refresh(true)}
          inCapsule
        />
      ) : ecosystem === 'efmi' ? (
        <button
          type="button"
          className="lib-cap-btn"
          disabled={ctl.busy}
          title={t('library.efmiBatch', '批量转换 EFMI')}
          aria-label={t('library.efmiBatch', '批量转换 EFMI')}
          onClick={() => void runEfmiBatch()}
        >
          <ConvertIcon size={14} />
        </button>
      ) : (
        <button
          type="button"
          className="lib-cap-btn"
          title={t('nav.bemConvert', 'BEM 转换')}
          aria-label={t('nav.bemConvert', 'BEM 转换')}
          onClick={() => void navigate({ to: '/eco/bem/convert' })}
        >
          <ConvertIcon size={14} />
        </button>
      )}

      {/* Bespoke Studio Manage Popover inside Capsule 2 */}
      <div className="lib-cap-slot">
        <button
          type="button"
          className={`lib-cap-btn ${manageOpen ? 'is-active' : ''}`}
          aria-expanded={manageOpen}
          title={t('library.manageTools', '管理与维护工具')}
          aria-label={t('library.manageTools', '管理与维护工具')}
          onClick={() => {
            if (!manageOpen && (ecosystem === 'eff' || ecosystem === 'efmi')) {
              void ctl.refreshTrash();
            }
            setManageOpen((v) => !v);
          }}
        >
          <SlidersIcon size={14} />
          {manageBadgeCount > 0 ? (
            <span className="lib-cap-dot is-gold" aria-hidden="true" />
          ) : null}
        </button>

        {manageOpen ? (
          <>
            <div
              className="lib-manage-backdrop"
              onClick={() => setManageOpen(false)}
            />
            <div className="lib-manage-popover" role="menu">
              <div className="lib-manage-toggle-row">
                <span className="lib-manage-toggle-label">
                  {t('library.exclusivePerChar', '同角色互斥')}
                </span>
                <PillToggle
                  checked={ctl.exclusivePerChar}
                  onChange={ctl.setExclusivePerChar}
                  label={t('library.exclusivePerChar', '同角色互斥')}
                />
              </div>
              <div className="lib-manage-sep" />

              {ecosystem === 'eff' ? (
                <button
                  type="button"
                  role="menuitem"
                  className="lib-manage-item"
                  disabled={!ctl.groupsReady}
                  onClick={() => {
                    setManageOpen(false);
                    setGroupsDialog({ open: true, target: null });
                  }}
                >
                  <span className="lib-manage-ico">
                    <LibraryIcon size={14} />
                  </span>
                  <span className="lib-manage-lbl">
                    {t('library.manageGroups', '管理分组')}
                  </span>
                  {ctl.groups.length > 0 ? (
                    <span className="lib-manage-cnt">{ctl.groups.length}</span>
                  ) : null}
                </button>
              ) : null}

              {ecosystem !== 'bem' && ctl.allCoverCount > 0 ? (
                <button
                  type="button"
                  role="menuitem"
                  className="lib-manage-item"
                  onClick={() => {
                    setManageOpen(false);
                    ctl.setCoverPromptOpen(true);
                  }}
                >
                  <span className="lib-manage-ico">
                    <CameraIcon size={14} />
                  </span>
                  <span className="lib-manage-lbl">
                    {t('library.coverBatch', '生成封面')}
                  </span>
                  {ctl.coverlessItems.length > 0 ? (
                    <span className="lib-manage-cnt is-accent">
                      {ctl.coverlessItems.length}
                    </span>
                  ) : null}
                </button>
              ) : null}

              {scanDir ? (
                <button
                  type="button"
                  role="menuitem"
                  className="lib-manage-item"
                  onClick={() => {
                    setManageOpen(false);
                    void openLocalPath(scanDir);
                  }}
                >
                  <span className="lib-manage-ico">
                    <FolderIcon size={14} />
                  </span>
                  <span className="lib-manage-lbl">
                    {t('common.openDir', '打开目录')}
                  </span>
                </button>
              ) : null}

              {ecosystem === 'eff' || ecosystem === 'efmi' ? (
                <>
                  <div className="lib-manage-sep" />
                  <button
                    type="button"
                    role="menuitem"
                    className="lib-manage-item"
                    onClick={() => {
                      setManageOpen(false);
                      setIgnoreOpen(true);
                    }}
                  >
                    <span className="lib-manage-ico">
                      <CloseIcon size={13} />
                    </span>
                    <span className="lib-manage-lbl">
                      {t('library.ignoreList', '忽略名单')}
                    </span>
                    {ctl.ignoredFolders.length > 0 ? (
                      <span className="lib-manage-cnt">{ctl.ignoredFolders.length}</span>
                    ) : null}
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="lib-manage-item"
                    onClick={() => {
                      setManageOpen(false);
                      void ctl.refreshTrash();
                      setTrashOpen(true);
                    }}
                  >
                    <span className="lib-manage-ico">
                      <TrashIcon size={14} />
                    </span>
                    <span className="lib-manage-lbl">
                      {t('library.trash', '回收站')}
                    </span>
                    {ctl.trashItems.length > 0 ? (
                      <span className="lib-manage-cnt">{ctl.trashItems.length}</span>
                    ) : null}
                  </button>
                </>
              ) : null}
            </div>
          </>
        ) : null}
      </div>

      <button
        type="button"
        className="lib-cap-btn"
        onClick={() => ctl.refresh(true)}
        disabled={ctl.scanning}
        title={t('deps.probe', '刷新')}
        aria-label={t('deps.probe', '刷新')}
      >
        <RefreshIcon size={13} className={ctl.scanning ? 'lib-spin' : undefined} />
      </button>
    </>
  );

  const importAction = (
    <button
      type="button"
      className="lib-head-btn is-primary"
      disabled={ctl.busy}
      onClick={() => {
        if (ecosystem === 'eff' || ecosystem === 'efmi') {
          ctl.setImportOpen((v) => !v);
        } else {
          void ctl.handleImportEco();
        }
      }}
    >
      <PlusIcon size={13} />
      <span>{t('library.import', '导入')}</span>
    </button>
  );

  return (
    <PageContainer fullHeight>
      <div className="lib-split">
        {ctl.showCharRail ? (
          <LibraryCharRail
            ecosystem={ecosystem}
            enabledEcosystems={enabledEcosystems}
            onSwitchEcosystem={switchEcosystem}
            totalCount={ctl.entries.length}
            charStats={ctl.charStats}
            catalogChars={ctl.catalogChars}
            charFilter={ctl.charFilter}
            onSelectChar={ctl.selectChar}
            charSearch={ctl.charSearch}
            onChangeCharSearch={ctl.setCharSearch}
            groups={ctl.groupStats}
            groupFilter={ctl.groupFilter}
            onSelectGroup={ctl.selectGroup}
            onManageGroups={
              ecosystem === 'eff' && ctl.groupsReady
                ? () => setGroupsDialog({ open: true, target: null })
                : undefined
            }
            onNewGroup={
              ecosystem === 'eff' && ctl.groupsReady ? () => setNewGroupOpen(true) : undefined
            }
            showGroups={ecosystem === 'eff'}
          />
        ) : null}

        <div className="lib-right-col">
          <LibraryToolbar
            showCharRail={ctl.showCharRail}
            onToggleCharRail={() => ctl.setShowCharRail((v) => !v)}
            charFilter={ctl.charFilter}
            onSelectChar={ctl.selectChar}
            totalCount={ctl.entries.length}
            charStats={ctl.charStats}
            catalogChars={ctl.catalogChars}
            ecosystem={ecosystem}
            enabledEcosystems={enabledEcosystems}
            onSwitchEcosystem={switchEcosystem}
            statusFilter={ctl.statusFilter}
            onChangeStatusFilter={ctl.setStatusFilter}
            statusCounts={ctl.statusCounts}
            leftExtra={profileControl}
            activeBadge={activeFilterBadge}
            query={ctl.query}
            onChangeQuery={ctl.setQuery}
            sortMode={ctl.sortMode}
            onChangeSortMode={ctl.setSortMode}
            viewMode={ctl.viewMode}
            onChangeViewMode={ctl.switchViewMode}
            selectMode={ctl.selectMode}
            onToggleSelectMode={() => {
              if (ctl.selectMode) {
                ctl.clearChecked();
              }
              ctl.setSelectMode(!ctl.selectMode);
            }}
            selectedCount={selectedCount}
            toolsCapsule={toolsCapsule}
            primaryAction={importAction}
          />

          {ctl.scan && conflictLabels.length > 0 ? (
            <StudioCard tone="warn" padding="8px 12px" style={{ marginBottom: 8, flexShrink: 0 }}>
              <Text size={200}>
                {t('library.conflictNotice', '检测到同角色多模组同时激活：{{chars}}', {
                  chars: conflictLabels.join('、'),
                })}
              </Text>
            </StudioCard>
          ) : null}

          {(ecosystem === 'eff' || ecosystem === 'efmi') && ctl.importOpen ? (
            <EffImportCard
              ecosystem={ecosystem}
              busy={ctl.busy}
              setBusy={ctl.setBusy}
              onImported={() => ctl.setImportOpen(false)}
              onError={ctl.setError}
            />
          ) : null}

          {ecosystem === 'bem' && ctl.scan?.isLiveBeDir === false && scanDir ? (
            <StudioCard tone="info" padding="7px 12px" style={{ marginBottom: 8, flexShrink: 0 }}>
              <Text size={200}>
                {t('bem.localLibraryHint', '未检测到本机 Better Endfield，当前使用本地 BEM 库目录')}：
                {scanDir}
              </Text>
            </StudioCard>
          ) : null}

          {ctl.notice ? (
            <StudioCard tone="ok" padding="8px 12px" style={{ marginBottom: 8, flexShrink: 0 }}>
              <Text size={200}>{ctl.notice}</Text>
            </StudioCard>
          ) : null}

          {ctl.error && ctl.error !== 'game-dir-missing' ? (
            <StudioCard tone="warn" padding="8px 12px" style={{ marginBottom: 8, flexShrink: 0 }}>
              <Text size={200} style={{ color: '#F87171' }}>
                {ctl.error.slice(0, 180)}
              </Text>
            </StudioCard>
          ) : null}

          {ctl.selectMode ? (
            <div className="lib-bulk-bar" role="region" aria-label={t('library.multiSelect', '多选')}>
              <div className="lib-bulk-left">
                <span className="lib-bulk-count lib-tabular">
                  {t('library.selectedCountLabel', '已选 {{count}} 项', { count: selectedCount })}
                </span>
                <button
                  type="button"
                  className="lib-head-btn"
                  onClick={ctl.selectAllFiltered}
                  disabled={ctl.filtered.length === 0}
                >
                  {t('library.selectAllFiltered', '全选当前')}
                </button>
                {selectedCount > 0 ? (
                  <button type="button" className="lib-head-btn" onClick={ctl.clearChecked}>
                    {t('library.clearSelection', '清除选择')}
                  </button>
                ) : null}
              </div>
              <div className="lib-bulk-actions">
                <button
                  type="button"
                  className="lib-head-btn"
                  disabled={!selectedCount || ctl.busy}
                  onClick={() => void ctl.handleBatchAction('activate', selectedItems)}
                >
                  {t('library.batchActivate', '批量启用')}
                </button>
                <button
                  type="button"
                  className="lib-head-btn"
                  disabled={!selectedCount || ctl.busy}
                  onClick={() => void ctl.handleBatchAction('deactivate', selectedItems)}
                >
                  {ecosystem === 'eff'
                    ? t('library.batchArchive', '批量停用/归档')
                    : t('library.batchDeactivate', '批量停用')}
                </button>
                {ecosystem === 'eff' && ctl.groupsReady ? (
                  <button
                    type="button"
                    className="lib-head-btn"
                    disabled={!selectedCount || ctl.busy}
                    onClick={() => setAssignDialog({ open: true, items: selectedItems })}
                  >
                    {t('library.assignGroupBatch', '批量分组')}
                  </button>
                ) : null}
                {ecosystem !== 'bem' ? (
                  <button
                    type="button"
                    className="lib-head-btn"
                    disabled={!selectedCount || ctl.busy}
                    onClick={ctl.startCoverForSelected}
                  >
                    <CameraIcon size={13} />
                    <span>{t('library.coverSelected', '生成所选封面')}</span>
                  </button>
                ) : null}
                {ecosystem === 'eff' && selectedCount === 1 ? (
                  <TextureLinkButton key={selectedItems[0].path} model={selectedItems[0].id} />
                ) : null}
                {ecosystem === 'efmi' ? (
                  <button
                    type="button"
                    className="lib-head-btn"
                    disabled={!selectedCount || ctl.busy}
                    onClick={() => {
                      sessionStorage.setItem(
                        'textures-efmi',
                        JSON.stringify(selectedItems.map((i) => i.path).filter(Boolean)),
                      );
                      void navigate({ to: '/textures' });
                    }}
                  >
                    <ImageIcon size={13} />
                    <span>{t('library.importAsTexturePack', '导入为贴图包')}</span>
                  </button>
                ) : null}
                {selectedUpgradable.length > 0 ? (
                  <button
                    type="button"
                    className="lib-head-btn is-primary"
                    disabled={ctl.busy}
                    onClick={() => void ctl.handleReconvertItems(selectedUpgradable)}
                  >
                    <ConvertIcon size={13} />
                    <span>
                      {t('library.batchReconvert', '批量重转')} ({selectedUpgradable.length})
                    </span>
                  </button>
                ) : null}
                <button
                  type="button"
                  className="lib-head-btn lib-head-btn-danger"
                  disabled={!selectedCount || ctl.busy}
                  onClick={() => setBatchTrashConfirmOpen(true)}
                >
                  <TrashIcon size={13} />
                  <span>
                    {ecosystem === 'bem'
                      ? t('library.batchDelete', '批量删除')
                      : t('library.batchTrash', '移入回收站')}
                  </span>
                </button>
              </div>
            </div>
          ) : null}

          {ecosystem === 'eff' &&
          !ctl.upgradeBannerDismissed &&
          ctl.upgradableReadyItems.length > 0 ? (
            <div className="lib-upgrade-strip">
              <div className="lib-upgrade-strip-text">
                <span>
                  {t('library.upgradeBannerReady', '转换器有重要更新：{{count}} 个已转换模组可一键升级', {
                    count: ctl.upgradableReadyItems.length,
                  })}
                </span>
                {ctl.upgradableMissingItems.length > 0 ? (
                  <button
                    type="button"
                    className="lib-upgrade-link"
                    onClick={() =>
                      ctl.setUpgradeFilter(ctl.upgradeFilter === 'missing' ? 'none' : 'missing')
                    }
                  >
                    {t('library.upgradeBannerMissing', '（另有 {{count}} 个缺少原 EFMI）', {
                      count: ctl.upgradableMissingItems.length,
                    })}
                  </button>
                ) : null}
              </div>
              <div className="lib-upgrade-strip-actions">
                <button
                  type="button"
                  className="lib-head-btn"
                  onClick={() =>
                    ctl.setUpgradeFilter(ctl.upgradeFilter === 'ready' ? 'none' : 'ready')
                  }
                >
                  {ctl.upgradeFilter === 'ready'
                    ? t('library.showAll', '显示全部')
                    : t('library.filterUpgradable', '仅看可升级')}
                </button>
                <button
                  type="button"
                  className="lib-head-btn is-primary"
                  disabled={ctl.busy}
                  onClick={() => void ctl.handleReconvertItems(ctl.upgradableReadyItems)}
                >
                  {t('library.reconvertAllReady', '全部加入重转')}
                </button>
                <button
                  type="button"
                  className="lib-head-icon-btn"
                  aria-label={t('common.close', '关闭')}
                  onClick={() => ctl.setUpgradeBannerDismissed(true)}
                >
                  ×
                </button>
              </div>
            </div>
          ) : null}
          {ctl.scan == null ? (
            <div style={{ padding: 56, textAlign: 'center' }}>
              <Spinner />
            </div>
          ) : ctl.filtered.length === 0 ? (
            <StudioCard padding="32px 24px" className="lib-empty-card">
              <div className="lib-empty-icon">
                <LibraryIcon size={22} />
              </div>
              <Text size={300} weight="semibold" style={{ color: 'var(--studio-text)' }}>
                {ctl.entries.length === 0 && !ctl.hasActiveFilters
                  ? ecosystem === 'efmi'
                    ? t('efmi.emptyTitle', '未扫描到 EFMI 模组')
                    : ecosystem === 'bem'
                      ? t('bem.emptyTitle', '当前还没有 BEM 模组')
                      : t('library.emptyTitle', '当前还没有模组')
                  : t('library.emptyFilter', '没有符合当前筛选条件的模组')}
              </Text>
              {ctl.entries.length === 0 && !ctl.hasActiveFilters ? (
                <Text size={200} className="lib-empty-hint">
                  {ecosystem === 'efmi'
                    ? t(
                        'efmi.emptyHint',
                        '可在依赖与设置页指定 XXMI EFMI Mods 目录，或直接将模组压缩包拖入窗口。',
                      )
                    : ecosystem === 'bem'
                      ? t(
                          'bem.emptyHint',
                          '点击右上角「BEM 转换」把 EFMI 模组转成 .bem，或直接拖入 .bem 文件。',
                        )
                      : t(
                          'library.emptyHint',
                          '可直接将 EFF 模组包或 EFMI 压缩包拖入窗口，或点击右上角导入。',
                        )}
                </Text>
              ) : ctl.hasActiveFilters ? (
                <Button size="small" appearance="secondary" onClick={ctl.resetFilters}>
                  {t('library.clearFilters', '重置筛选')}
                </Button>
              ) : null}
            </StudioCard>
          ) : ctl.viewMode === 'grid' ? (
            <div className="lib-scroll-area" ref={setGridEl}>
              <VirtualRows rows={rows} rowHeight={rowHeight} scrollElement={gridEl} overscan={4}>
                {(vRow) => {
                  const rowEntries = rows[vRow.index];
                  return (
                    <div
                      className="lib-grid-row"
                      style={{
                        transform: `translateY(${vRow.start}px)`,
                        height: rowHeight,
                      }}
                    >
                      {rowEntries.map((item) => (
                        <LibraryGridCard
                          key={modRowKey(item)}
                          item={item}
                          charLabel={ctl.displayCharOf(item)}
                          coverHeight={coverHeight}
                          selected={ctl.selectedId === item.id}
                          checked={Boolean(ctl.checkedIds[item.id])}
                          selectMode={ctl.selectMode}
                          showImportDate={showImportDateOnCard}
                          pending={Boolean(ctl.pendingIds[item.id])}
                          onSelect={() => ctl.setSelectedId(item.id)}
                          onToggleChecked={() => ctl.toggleChecked(item.id)}
                          onToggle={() => void ctl.handleToggleItem(item)}
                          onArchive={
                            ecosystem === 'eff'
                              ? () => void ctl.runEffAction('library.archive', item)
                              : undefined
                          }
                          onEdit={() => setEditing(item)}
                          onDelete={() => ctl.setDeleteTarget(item)}
                          onKeybind={
                            ecosystem === 'eff'
                              ? () => ctl.setKeybindTarget(item)
                              : undefined
                          }
                          onOpenBemOptions={
                            ecosystem === 'bem'
                              ? () => ctl.setBemPresetTarget(item)
                              : undefined
                          }
                          onPreview3d={() => ctl.openInViewer(item)}
                          onOptimizeLod={
                            ecosystem === 'eff'
                              ? () => ctl.openInViewer(item, 'lod')
                              : undefined
                          }
                          onGenerateCover={
                            ecosystem !== 'bem'
                              ? () => ctl.startCoverForItem(item)
                              : undefined
                          }
                          onRename={
                            ecosystem === 'eff' ? () => setRenameTarget(item) : undefined
                          }
                          onAssignGroup={
                            ecosystem === 'eff' && ctl.groupsReady
                              ? () => setAssignDialog({ open: true, items: [item] })
                              : undefined
                          }
                          onIgnore={
                            ecosystem === 'eff' || ecosystem === 'efmi'
                              ? () => void ctl.handleIgnoreItem(item)
                              : undefined
                          }
                          onSendToConvert={(targetEco) => ctl.sendToConvert(item, targetEco)}
                          onOpenDir={() => void openLocalPath(item.path)}
                          onLightbox={(url) => ctl.setLightbox({ title: item.name, url })}
                        />
                      ))}
                      {rowEntries.length < columns
                        ? Array.from({ length: columns - rowEntries.length }).map(
                            (_unused, i) => <div key={`pad-${i}`} style={{ flex: '1 1 0' }} />,
                          )
                        : null}
                    </div>
                  );
                }}
              </VirtualRows>
            </div>
          ) : (
            <StudioCard padding="0" className="lib-list-card">
              <div className="lib-list-header">
                <span>{t('library.colPreview', '预览')}</span>
                <span>{t('workspace.character', '角色')}</span>
                <span>{t('library.colName', '模组名称')}</span>
                <span>{t('home.colStatus', '状态')}</span>
                <span>
                  {ecosystem === 'bem'
                    ? t('bem.optionsBtn', '选项')
                    : t('library.keybinds', '键位')}
                </span>
                <span>{t('library.colSize', '大小')}</span>
                <span>{t('library.colImported', '导入日期')}</span>
                <span>{t('home.colAction', '操作')}</span>
              </div>
              <div className="lib-list-scroll" ref={setListEl}>
                <VirtualRows
                  rows={ctl.filtered}
                  rowHeight={LIST_ROW_HEIGHT}
                  scrollElement={listEl}
                  itemKey={modRowKey}
                  overscan={10}
                >
                  {(vRow) => {
                    const item = ctl.filtered[vRow.index];
                    return (
                      <LibraryListRow
                        item={item}
                        charLabel={ctl.displayCharOf(item)}
                        rowIndex={vRow.index}
                        startOffset={vRow.start}
                        pending={Boolean(ctl.pendingIds[item.id])}
                        checked={Boolean(ctl.checkedIds[item.id])}
                        selectMode={ctl.selectMode}
                        onToggleChecked={() => ctl.toggleChecked(item.id)}
                        onToggle={() => void ctl.handleToggleItem(item)}
                        onPreview3d={() => ctl.openInViewer(item)}
                        onOptimizeLod={
                          ecosystem === 'eff'
                            ? () => ctl.openInViewer(item, 'lod')
                            : undefined
                        }
                        onKeybind={
                          ecosystem === 'eff' ? () => ctl.setKeybindTarget(item) : undefined
                        }
                        onOpenBemOptions={
                          ecosystem === 'bem'
                            ? () => ctl.setBemPresetTarget(item)
                            : undefined
                        }
                        onGenerateCover={
                          ecosystem !== 'bem' ? () => ctl.startCoverForItem(item) : undefined
                        }
                        onRename={
                          ecosystem === 'eff' ? () => setRenameTarget(item) : undefined
                        }
                        onAssignGroup={
                          ecosystem === 'eff' && ctl.groupsReady
                            ? () => setAssignDialog({ open: true, items: [item] })
                            : undefined
                        }
                        onIgnore={
                          ecosystem === 'eff' || ecosystem === 'efmi'
                            ? () => void ctl.handleIgnoreItem(item)
                            : undefined
                        }
                        onSendToConvert={(targetEco) => ctl.sendToConvert(item, targetEco)}
                        onOpenDir={() => void openLocalPath(item.path)}
                        onEdit={() => setEditing(item)}
                        onDelete={() => ctl.setDeleteTarget(item)}
                        onLightbox={(url) => ctl.setLightbox({ title: item.name, url })}
                      />
                    );
                  }}
                </VirtualRows>
              </div>
            </StudioCard>
          )}
        </div>
      </div>

      {editing ? (
        <ModInfoDialog
          item={editing}
          charLabel={ctl.displayCharOf(editing)}
          onClose={() => setEditing(null)}
          onSave={ctl.saveInfo}
          onPreview3d={() => ctl.openInViewer(editing)}
          onGenerateCover={
            ecosystem !== 'bem' ? () => ctl.startCoverForItem(editing) : undefined
          }
          onRename={ecosystem === 'eff' ? () => setRenameTarget(editing) : undefined}
          onReconvert={
            ecosystem === 'eff'
              ? async (target, overrideSourcePath) => {
                  await ctl.handleReconvertItems([target], overrideSourcePath);
                }
              : undefined
          }
          onMetaChanged={() => ctl.refresh(false)}
        />
      ) : null}

      <Dialog
        open={batchTrashConfirmOpen}
        onOpenChange={(_ev, data) => {
          if (!data.open && !ctl.busy) setBatchTrashConfirmOpen(false);
        }}
      >
        <DialogSurface style={{ maxWidth: 440 }}>
          <DialogBody>
            <DialogTitle>
              {ecosystem === 'bem'
                ? t('library.batchDeleteTitle', '确认批量删除')
                : t('library.batchTrashTitle', '确认批量移入回收站')}
            </DialogTitle>
            <DialogContent>
              <Text size={300}>
                {ecosystem === 'bem'
                  ? t(
                      'library.batchDeleteConfirm',
                      '即将删除已选的 {{count}} 个 BEM 模组包，此操作不可撤销。',
                      { count: selectedCount },
                    )
                  : t(
                      'library.batchTrashConfirm',
                      '即将把已选的 {{count}} 个模组移入回收站，可在「管理 → 回收站」中随时恢复。',
                      { count: selectedCount },
                    )}
              </Text>
            </DialogContent>
            <DialogActions>
              <Button disabled={ctl.busy} onClick={() => setBatchTrashConfirmOpen(false)}>
                {t('common.cancel', '取消')}
              </Button>
              <Button
                appearance="primary"
                disabled={ctl.busy}
                onClick={() => {
                  const targets = [...selectedItems];
                  setBatchTrashConfirmOpen(false);
                  void ctl.handleBatchAction(ecosystem === 'bem' ? 'delete' : 'trash', targets);
                }}
              >
                {ecosystem === 'bem'
                  ? t('library.batchDelete', '批量删除')
                  : t('library.batchTrash', '移入回收站')}
              </Button>
            </DialogActions>
          </DialogBody>
        </DialogSurface>
      </Dialog>
      <LibraryDeleteDialog
        ecosystem={ecosystem}
        target={ctl.deleteTarget}
        onCancel={() => ctl.setDeleteTarget(null)}
        onConfirm={(permanent) => void ctl.handleConfirmDelete(permanent)}
      />

      <LibraryTrashDialog
        open={trashOpen}
        items={ctl.trashItems}
        busy={ctl.trashBusy}
        onClose={() => setTrashOpen(false)}
        onRefresh={() => void ctl.refreshTrash()}
        onRestore={(id) => void ctl.handleRestoreTrash(id)}
        onPurge={(id) => void ctl.handlePurgeTrash(id)}
      />

      <LibraryIgnoreDialog
        open={ignoreOpen}
        patterns={ctl.ignoredFolders}
        onClose={() => setIgnoreOpen(false)}
        onAdd={ctl.handleAddIgnorePattern}
        onRemove={ctl.handleRemoveIgnorePattern}
      />

      <LibraryRenameDialog
        target={renameTarget}
        busy={ctl.renameBusy}
        onClose={() => setRenameTarget(null)}
        onRename={async (newName) => {
          if (renameTarget) {
            await ctl.handleRenameItem(renameTarget, newName);
          }
        }}
      />

      <LibraryGroupsDialog
        open={groupsDialog.open}
        groups={ctl.groups}
        mods={ctl.entries}
        charAssignments={{
          overrides: ctl.charOverrides,
          ungrouped: ctl.ungroupedKeys,
        }}
        target={groupsDialog.target}
        targetKey={groupsDialog.target ? modLogicalKey(groupsDialog.target) : undefined}
        onClose={() => setGroupsDialog({ open: false, target: null })}
        onSave={ctl.handleSaveGroups}
      />

      <LibraryAssignGroupDialog
        open={assignDialog.open}
        items={assignDialog.items}
        groups={ctl.groups}
        mods={ctl.entries}
        currentLabelOf={ctl.displayCharOf}
        onClose={() => setAssignDialog({ open: false, items: [] })}
        onAssign={handleAssignGroup}
      />

      <LibraryNewGroupDialog
        open={newGroupOpen}
        onClose={() => setNewGroupOpen(false)}
        onCreate={async (name) => {
          await ctl.handleSaveGroups([
            ...ctl.groups,
            {
              id: `g-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
              name,
              order: ctl.groups.length,
              members: [],
            },
          ]);
        }}
      />

      <LibraryLightboxDialog
        lightbox={ctl.lightbox}
        onClose={() => ctl.setLightbox(null)}
      />
      <LibraryCoverBatchDialog
        open={ctl.coverPromptOpen}
        count={ctl.coverlessItems.length}
        totalCount={ctl.allCoverCount}
        onCancel={() => ctl.setCoverPromptOpen(false)}
        onConfirm={(mode) => ctl.startCoverGeneration(mode)}
      />

      {ctl.keybindTarget ? (
        <KeybindEditor
          entry={{
            folder_name: ctl.keybindTarget.id,
            in_mods: ctl.keybindTarget.inActiveDir,
          }}
          onClose={() => ctl.setKeybindTarget(null)}
        />
      ) : null}

      <BemModOptionsDialog
        target={ctl.bemPresetTarget}
        onClose={() => ctl.setBemPresetTarget(null)}
        onSaved={(nextScan) => {
          if (nextScan) {
            ctl.setScan(normalizeEcoScan(nextScan));
          }
          ctl.setBemPresetTarget(null);
          ctl.setNotice(t('bem.selectionSaved', '已保存到 runtime.ini'));
        }}
        onError={ctl.setError}
      />
    </PageContainer>
  );
}

export const UnifiedLibraryPage = LibraryPage;
