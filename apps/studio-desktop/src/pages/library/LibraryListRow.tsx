/** Virtualized 7-column list row for the unified EFF / EFMI / BEM Mod Library. */
import { memo, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Menu,
  MenuItem,
  MenuList,
  MenuPopover,
  MenuTrigger,
  Spinner,
} from '@fluentui/react-components';
import {
  ConvertIcon,
  FolderIcon,
  GridIcon,
  KeyIcon,
  SlidersIcon,
  ViewerIcon,
} from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import { studioFileUrl } from '../../files/studioFileUrl';
import {
  formatShortImportDate,
  hasBemPresetOptions,
  type LibraryItem,
} from './libraryTypes';

function ListThumb({ url, onClick }: { url: string | null; onClick: () => void }) {
  const [err, setErr] = useState(false);

  useEffect(() => {
    setErr(false);
  }, [url]);

  if (!url || err) {
    return (
      <div
        style={{
          width: 42,
          height: 42,
          borderRadius: 7,
          backgroundColor: 'var(--studio-card-subtle)',
          border: '1px solid var(--studio-border)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          color: 'var(--studio-text-muted)',
        }}
      >
        <FolderIcon size={16} />
      </div>
    );
  }
  return (
    <img
      src={url}
      alt=""
      loading="lazy"
      onError={() => setErr(true)}
      onClick={onClick}
      style={{
        width: 42,
        height: 42,
        borderRadius: 7,
        border: '1px solid var(--studio-border)',
        objectFit: 'cover',
        objectPosition: '50% 18%',
        cursor: 'pointer',
        display: 'block',
      }}
    />
  );
}

export const LibraryListRow = memo(function LibraryListRow({
  item,
  charLabel,
  rowIndex,
  startOffset,
  pending,
  checked = false,
  selectMode = false,
  onToggleChecked,
  onToggle,
  onPreview3d,
  onOptimizeLod,
  onKeybind,
  onOpenBemOptions,
  onGenerateCover,
  onRename,
  onAssignGroup,
  onIgnore,
  onSendToConvert,
  onOpenDir,
  onEdit,
  onDelete,
  onLightbox,
}: {
  item: LibraryItem;
  charLabel: string;
  rowIndex: number;
  startOffset: number;
  pending: boolean;
  checked?: boolean;
  selectMode?: boolean;
  onToggleChecked?: () => void;
  onToggle: () => void;
  onPreview3d: () => void;
  onOptimizeLod?: () => void;
  onKeybind?: () => void;
  onOpenBemOptions?: () => void;
  onGenerateCover?: () => void;
  onRename?: () => void;
  onAssignGroup?: () => void;
  onIgnore?: () => void;
  onSendToConvert: (targetEco: 'eff' | 'bem') => void;
  onOpenDir: () => void;
  onEdit: () => void;
  onDelete: () => void;
  onLightbox: (url: string) => void;
}) {
  const { t } = useTranslation();
  const [convertMenuOpen, setConvertMenuOpen] = useState(false);
  const [moreMenuOpen, setMoreMenuOpen] = useState(false);
  const cover = item.info?.cover;
  const previewUrl = cover ?? (item.preview
    ? studioFileUrl(item.preview.rootId, item.preview.relativePath)
    : null);
  const fullUrl = cover ?? (item.previewFull
    ? studioFileUrl(item.previewFull.rootId, item.previewFull.relativePath)
    : previewUrl);
  const hasBemOpts = item.ecosystem === 'bem' && hasBemPresetOptions(item);
  const shortDate = formatShortImportDate(item.importedAt ?? 0, item.importedAtIso);

  const statusPill =
    item.ecosystem === 'eff' ? (
      <StatusPill
        tone={item.enabled ? 'success' : item.inActiveDir ? 'warning' : 'neutral'}
      >
        {item.enabled
          ? t('library.active', '已激活')
          : item.inActiveDir
            ? t('library.inMods', '已安装')
            : t('library.archived', '已归档')}
      </StatusPill>
    ) : (
      <StatusPill tone={item.enabled ? 'success' : 'neutral'}>
        {item.enabled ? t('library.active', '已激活') : t('loader.disabled', '已停用')}
      </StatusPill>
    );

  return (
    <div
      className="lib-list-row"
      style={{
        transform: `translateY(${startOffset}px)`,
        backgroundColor: item.enabled
          ? 'rgba(16, 185, 129, 0.06)'
          : rowIndex % 2 === 1
            ? 'var(--studio-card-subtle)'
            : undefined,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        {selectMode && onToggleChecked ? (
          <input
            type="checkbox"
            checked={checked}
            aria-label={t('library.selectMod', '选择模组')}
            onChange={onToggleChecked}
          />
        ) : null}
        <ListThumb
          url={previewUrl}
          onClick={() => {
            if (selectMode && onToggleChecked) {
              onToggleChecked();
              return;
            }
            if (fullUrl) {
              onLightbox(fullUrl);
            }
          }}
        />
      </div>
      <div className="lib-ellipsis" title={charLabel}>
        <span style={{ fontSize: 12.5 }}>{charLabel}</span>
      </div>
      <div className="lib-ellipsis" title={item.name}>
        <button
          type="button"
          className="lib-list-name-btn"
          onClick={() => {
            if (selectMode && onToggleChecked) {
              onToggleChecked();
              return;
            }
            onEdit();
          }}
        >
          {item.name}
        </button>
      </div>
      <div style={{ display: 'flex', gap: 4, alignItems: 'center', minWidth: 0 }}>
        {statusPill}
      </div>
      <div className="lib-tabular" style={{ fontSize: 12 }}>
        {item.switchCount || '—'}
      </div>
      <div className="lib-tabular" style={{ fontSize: 12 }}>
        {item.sizeMb.toFixed(1)} MB
      </div>
      <div
        className="lib-tabular lib-ellipsis"
        style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}
        title={item.importedAtIso || shortDate}
      >
        {shortDate || '—'}
      </div>
      <div style={{ display: 'flex', gap: 5, alignItems: 'center', whiteSpace: 'nowrap' }}>
        <button
          type="button"
          className="lib-toggle-btn"
          data-active={item.enabled}
          disabled={pending}
          style={{ flex: 'none', minWidth: 66 }}
          onClick={onToggle}
        >
          {pending ? (
            <Spinner size="extra-tiny" />
          ) : item.enabled ? (
            t('library.deactivate', '停用')
          ) : (
            t('library.activate', '激活')
          )}
        </button>
        <button
          type="button"
          className="lib-icon-action"
          onClick={onPreview3d}
          title={t('library.preview3d', '在 3D 查看器中打开')}
          aria-label={t('library.preview3d', '在 3D 查看器中打开')}
        >
          <ViewerIcon size={14} />
        </button>
        {item.ecosystem === 'eff' ? (
          <>
            {onOptimizeLod ? (
              <button
                type="button"
                className="lib-icon-action"
                onClick={onOptimizeLod}
                title={t('library.optimizeLod', 'LOD 预览与自动生成')}
                aria-label={t('library.optimizeLod', 'LOD 预览与自动生成')}
              >
                <GridIcon size={14} />
              </button>
            ) : null}
            <button
              type="button"
              className="lib-icon-action"
              disabled={item.switchCount <= 0}
              onClick={onKeybind}
              title={t('library.keybinds', '键位')}
              aria-label={t('library.keybinds', '键位')}
            >
              <KeyIcon size={14} />
            </button>
          </>
        ) : item.ecosystem === 'bem' ? (
          <button
            type="button"
            className="lib-icon-action"
            disabled={!hasBemOpts}
            onClick={onOpenBemOptions}
            title={t('bem.optionsBtn', '选项')}
            aria-label={t('bem.optionsBtn', '选项')}
          >
            <SlidersIcon size={14} />
          </button>
        ) : (
          <Menu open={convertMenuOpen} onOpenChange={(_ev, data) => setConvertMenuOpen(data.open)}>
            <MenuTrigger disableButtonEnhancement>
              <button
                type="button"
                className="lib-icon-action"
                title={t('home.goConvert', '转换')}
                aria-label={t('home.goConvert', '转换')}
              >
                <ConvertIcon size={14} />
              </button>
            </MenuTrigger>
            <MenuPopover>
              {convertMenuOpen ? (
                <MenuList>
                  <MenuItem onClick={() => onSendToConvert('eff')}>
                    {t('efmi.convertToEff', '发送到 EFF 转换工作台')}
                  </MenuItem>
                  <MenuItem onClick={() => onSendToConvert('bem')}>
                    {t('efmi.convertToBem', '转换为 BEM')}
                  </MenuItem>
                </MenuList>
              ) : (
                <span />
              )}
            </MenuPopover>
          </Menu>
        )}
        <Menu open={moreMenuOpen} onOpenChange={(_ev, data) => setMoreMenuOpen(data.open)}>
          <MenuTrigger disableButtonEnhancement>
            <button type="button" className="lib-icon-action" aria-label={t('common.more', '更多')}>⋯</button>
          </MenuTrigger>
          <MenuPopover>
            {moreMenuOpen ? (
              <MenuList>
                <MenuItem onClick={onEdit}>
                  {t('library.detail.menuEntry', '详情与编辑')}
                </MenuItem>
                {onGenerateCover ? (
                  <MenuItem onClick={onGenerateCover}>
                    {t('library.generateCover', '生成封面')}
                  </MenuItem>
                ) : null}
                {onRename ? (
                  <MenuItem onClick={onRename}>
                    {t('library.renameTitle', '重命名文件夹')}
                  </MenuItem>
                ) : null}
                {onAssignGroup ? (
                  <MenuItem onClick={onAssignGroup}>
                    {t('library.groupsMenu', '分组…')}
                  </MenuItem>
                ) : null}
                <MenuItem disabled={!item.path} onClick={onOpenDir}>{t('library.openDir')}</MenuItem>
                {onIgnore ? (
                  <MenuItem onClick={onIgnore}>
                    {t('library.ignoreAction', '不再管理（忽略）')}
                  </MenuItem>
                ) : null}
                <MenuItem onClick={onDelete}>{t('library.deleteTitle')}</MenuItem>
              </MenuList>
            ) : (
              <span />
            )}
          </MenuPopover>
        </Menu>
      </div>
    </div>
  );
});
