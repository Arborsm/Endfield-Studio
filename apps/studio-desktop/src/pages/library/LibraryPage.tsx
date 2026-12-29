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
import { Button, Spinner, Text } from '@fluentui/react-components';
import { CameraIcon, ConvertIcon, FolderIcon, ImageIcon, LibraryIcon, PlusIcon, RefreshIcon } from '../../components/Icons';
import { LibraryProfileBar } from '../../components/LibraryProfileBar';
import {
  PageContainer,
  PageHeader,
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
  const selectedItems = useMemo(
    () => ctl.entries.filter((e) => ctl.checkedIds[e.id]),
    [ctl.entries, ctl.checkedIds],
  );
  const selectedCount = selectedItems.length;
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

  return (
    <PageContainer fullHeight>
      <PageHeader
        title={pageTitle}
        badge={
          activeGroupName ? (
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
          ) : undefined
        }
        actions={
          <div className="lib-head-bar">
            <LibraryProfileBar
              ecosystem={ecosystem}
              conflicts={ctl.conflicts}
              exclusive={ctl.exclusivePerChar}
              onChangeExclusive={ctl.setExclusivePerChar}
              onApplied={(nextScan) => {
                if (nextScan && typeof nextScan === 'object' && Array.isArray((nextScan as { entries?: unknown }).entries)) {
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
            <span className="lib-head-sep" aria-hidden="true" />
            <div className="lib-head-group">
              {ecosystem === 'eff' && selectedCount === 1 && (
                <TextureLinkButton key={selectedItems[0].path} model={selectedItems[0].id} />
              )}
              {ecosystem === 'eff' ? (
                <EffHeaderActions
                  busy={ctl.busy}
                  scanLoaded={ctl.scan != null}
                  onLibraryChanged={() => ctl.refresh(true)}
                />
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
              {ecosystem === 'efmi' ? (
                <button
                  type="button"
                  className="lib-head-btn"
                  disabled={ctl.busy}
                  onClick={() => void runEfmiBatch()}
                >
                  <ConvertIcon size={13} />
                  <span>{t('library.efmiBatch', '批量转换 EFMI')}</span>
                </button>
              ) : null}
              {ecosystem === 'bem' ? (
                <button
                  type="button"
                  className="lib-head-btn"
                  onClick={() => void navigate({ to: '/eco/bem/convert' })}
                >
                  <ConvertIcon size={13} />
                  <span>{t('nav.bemConvert', 'BEM 转换')}</span>
                </button>
              ) : null}
              {scanDir ? (
                <button
                  type="button"
                  className="lib-head-btn"
                  onClick={() => void openLocalPath(scanDir)}
                >
                  <FolderIcon size={13} />
                  <span>{t('common.openDir', '打开目录')}</span>
                </button>
              ) : null}
              {ecosystem !== 'bem' && ctl.allCoverCount > 0 ? (
                <button
                  type="button"
                  className="lib-head-btn"
                  onClick={() => ctl.setCoverPromptOpen(true)}
                  title={t('library.coverBatchHint', '为模组批量截取 3D 封面')}
                >
                  <CameraIcon size={13} />
                  <span>{t('library.coverBatch', '生成封面')}</span>
                  {ctl.coverlessItems.length > 0 ? (
                    <span className="lib-head-badge is-accent">{ctl.coverlessItems.length}</span>
                  ) : null}
                </button>
              ) : null}
              {ecosystem === 'eff' ? (
                <button
                  type="button"
                  className="lib-head-btn"
                  disabled={!ctl.groupsReady}
                  onClick={() => setGroupsDialog({ open: true, target: null })}
                  title={
                    ctl.groupsReady
                      ? t('library.manageGroups', '管理分组')
                      : t('library.groupsNotReady', '分组数据尚未载入，请稍后重试')
                  }
                >
                  <span>{t('library.manageGroups', '管理分组')}</span>
                  {ctl.groups.length > 0 ? (
                    <span className="lib-head-badge">{ctl.groups.length}</span>
                  ) : null}
                </button>
              ) : null}
              {ecosystem === 'eff' || ecosystem === 'efmi' ? (
                <>
                  <button
                    type="button"
                    className="lib-head-btn"
                    onClick={() => setIgnoreOpen(true)}
                    title={t('library.ignoreDialogTitle', '忽略名单（不再管理）')}
                  >
                    <span>{t('library.ignoreList', '忽略名单')}</span>
                    {ctl.ignoredFolders.length > 0 ? (
                      <span className="lib-head-badge">{ctl.ignoredFolders.length}</span>
                    ) : null}
                  </button>
                  <button
                    type="button"
                    className="lib-head-btn"
                    onClick={() => setTrashOpen(true)}
                    title={t('library.trashDialogTitle', '回收站')}
                  >
                    <span>{t('library.trash', '回收站')}</span>
                  </button>
                </>
              ) : null}
            </div>
            <span className="lib-head-sep" aria-hidden="true" />
            <div className="lib-head-group">
              <button
                type="button"
                className="lib-head-icon-btn"
                onClick={() => ctl.refresh(true)}
                disabled={ctl.scanning}
                title={t('deps.probe', '刷新')}
                aria-label={t('deps.probe', '刷新')}
              >
                <RefreshIcon size={13} className={ctl.scanning ? 'lib-spin' : undefined} />
              </button>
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
            </div>
          </div>
        }
      />

      {ctl.scan && conflictLabels.length > 0 ? (
        <StudioCard tone="warn" padding="9px 14px" style={{ marginBottom: 10, flexShrink: 0 }}>
          <Text size={200}>
            {t('library.conflictNotice', '检测到同角色多模组同时激活：{{chars}}', {
              chars: conflictLabels.join('、'),
            })}
          </Text>
        </StudioCard>
      ) : null}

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
        onGenerateSelectedCovers={ctl.startCoverForSelected}
        onAssignSelectedGroups={
          ecosystem === 'eff' && ctl.groupsReady
            ? () => setAssignDialog({ open: true, items: selectedItems })
            : undefined
        }
        onClearSelected={ctl.clearChecked}
      />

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
        <StudioCard tone="info" padding="7px 12px" style={{ marginBottom: 10, flexShrink: 0 }}>
          <Text size={200}>
            {t('bem.localLibraryHint', '未检测到本机 Better Endfield，当前使用本地 BEM 库目录')}：
            {scanDir}
          </Text>
        </StudioCard>
      ) : null}

      {ctl.notice ? (
        <StudioCard tone="ok" padding="8px 12px" style={{ marginBottom: 10, flexShrink: 0 }}>
          <Text size={200}>{ctl.notice}</Text>
        </StudioCard>
      ) : null}

      {ctl.error && ctl.error !== 'game-dir-missing' ? (
        <StudioCard tone="warn" padding="8px 12px" style={{ marginBottom: 10, flexShrink: 0 }}>
          <Text size={200} style={{ color: '#F87171' }}>
            {ctl.error.slice(0, 180)}
          </Text>
        </StudioCard>
      ) : null}

      <div className="lib-split">
        {ctl.showCharRail ? (
          <LibraryCharRail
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

      {editing && <ModInfoDialog item={editing} onClose={() => setEditing(null)} onSave={ctl.saveInfo} />}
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
