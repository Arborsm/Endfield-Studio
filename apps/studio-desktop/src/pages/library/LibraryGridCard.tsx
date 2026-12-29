/** Unified 4:3 Mod Library grid card supporting EFF, EFMI, and BEM ecosystems. */
import { memo, useState } from 'react';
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
  KeyIcon,
  SlidersIcon,
  ViewerIcon,
} from '../../components/Icons';
import { studioFileUrl } from '../../files/studioFileUrl';
import { ExportStaleBadge } from './EffModActions';
import {
  formatShortImportDate,
  hasBemPresetOptions,
  type LibraryItem,
} from './libraryTypes';

export const LibraryGridCard = memo(function LibraryGridCard({
  item,
  charLabel,
  coverHeight,
  selected,
  checked = false,
  selectMode = false,
  showImportDate = false,
  pending,
  onSelect,
  onToggleChecked,
  onToggle,
  onArchive,
  onEdit,
  onDelete,
  onKeybind,
  onOpenBemOptions,
  onPreview3d,
  onOptimizeLod,
  onGenerateCover,
  onRename,
  onAssignGroup,
  onIgnore,
  onSendToConvert,
  onOpenDir,
  onLightbox,
}: {
  item: LibraryItem;
  charLabel: string;
  coverHeight: number;
  selected: boolean;
  checked?: boolean;
  selectMode?: boolean;
  showImportDate?: boolean;
  pending: boolean;
  onSelect: () => void;
  onToggleChecked?: () => void;
  onToggle: () => void;
  onArchive?: () => void;
  onEdit: () => void;
  onDelete: () => void;
  onKeybind?: () => void;
  onOpenBemOptions?: () => void;
  onPreview3d: () => void;
  onOptimizeLod?: () => void;
  onGenerateCover?: () => void;
  onRename?: () => void;
  onAssignGroup?: () => void;
  onIgnore?: () => void;
  onSendToConvert: (targetEco: 'eff' | 'bem') => void;
  onOpenDir: () => void;
  onLightbox: (url: string) => void;
}) {
  const { t } = useTranslation();
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const [convertMenuOpen, setConvertMenuOpen] = useState(false);
  const [moreMenuOpen, setMoreMenuOpen] = useState(false);
  const cover = item.info?.cover;
  const previewUrl = cover ?? (item.preview
    ? studioFileUrl(item.preview.rootId, item.preview.relativePath)
    : null);
  const fullUrl = cover ?? (item.previewFull
    ? studioFileUrl(item.previewFull.rootId, item.previewFull.relativePath)
    : previewUrl);
  const bemVer =
    typeof item.meta.format_version === 'string' ? item.meta.format_version : '';
  const hasBemOpts = item.ecosystem === 'bem' && hasBemPresetOptions(item);
  const shortDate = showImportDate
    ? formatShortImportDate(item.importedAt ?? 0, item.importedAtIso)
    : '';

  return (
    <div
      className="lib-card studio-glass-card"
      data-active={item.enabled}
      data-selected={selected}
      data-checked={checked}
      data-select-mode={selectMode || undefined}
      onClick={() => {
        if (selectMode && onToggleChecked) {
          onToggleChecked();
          return;
        }
        onSelect();
        onEdit();
      }}
    >
      <div
        className="lib-cover"
        style={{ height: coverHeight }}
        onClick={(e) => {
          if (selectMode && onToggleChecked) {
            e.stopPropagation();
            onToggleChecked();
            return;
          }
          if (fullUrl) {
            e.stopPropagation();
            onLightbox(fullUrl);
          }
        }}
      >
        {selectMode ? (
          <span className="lib-cover-check" data-checked={checked} aria-hidden="true">
            {checked ? '✓' : ''}
          </span>
        ) : null}
        {previewUrl && previewUrl !== failedUrl ? (
          <img
            className="lib-cover-img"
            src={previewUrl}
            loading="lazy"
            decoding="async"
            onError={() => setFailedUrl(previewUrl)}
            alt=""
          />
        ) : (
          <div className="lib-cover-empty">
            <FolderIcon size={24} />
            <span>{t('library.noPreview', '暂无预览图')}</span>
          </div>
        )}
        <div className="lib-cover-top">
          <span className="lib-cover-pill lib-cover-pill-char">{charLabel}</span>
          <div className="lib-cover-badges">
            {item.ecosystem === 'eff' ? <ExportStaleBadge item={item} /> : null}
            {item.ecosystem === 'bem' && bemVer ? (
              <span className="lib-cover-pill lib-cover-pill-char">v{bemVer}</span>
            ) : null}
          </div>
        </div>
        {previewUrl && previewUrl !== failedUrl ? (
          <span className="lib-cover-zoom">{t('library.quickPreview', '点击放大')}</span>
        ) : null}
      </div>

      <div className="lib-card-body">
        <div className="lib-card-title" title={item.name}>
          {item.name}
        </div>
        <div className="lib-card-meta">
          <span>{item.sizeMb.toFixed(1)} MB</span>
          {shortDate ? (
            <span className="lib-tabular" title={item.importedAtIso || shortDate}>
              · {shortDate}
            </span>
          ) : item.switchCount > 0 ? (
            <span>
              · {item.switchCount}{' '}
              {item.ecosystem === 'bem'
                ? t('bem.optionsBtn', '选项')
                : t('library.keybinds', '键位')}
            </span>
          ) : null}
          {!shortDate && item.ecosystem === 'eff' && !item.enabled && item.inActiveDir ? (
            <span>· {t('library.inMods', '已安装')}</span>
          ) : null}
        </div>

        <div className="lib-card-actions" onClick={(e) => e.stopPropagation()}>
          <button
            type="button"
            className="lib-toggle-btn"
            data-active={item.enabled}
            disabled={pending}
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
              <button
                type="button"
                className="lib-icon-action"
                aria-label={t('common.more', '更多')}
                title={t('common.more', '更多')}
              >
                ⋯
              </button>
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
                  <MenuItem onClick={onPreview3d}>
                    {t('library.preview3d', '在 3D 查看器中打开')}
                  </MenuItem>
                  {item.ecosystem === 'eff' && onOptimizeLod ? (
                    <MenuItem onClick={onOptimizeLod}>
                      {t('library.optimizeLod', 'LOD 预览与自动生成')}
                    </MenuItem>
                  ) : null}
                  {item.ecosystem === 'efmi' ? (
                    <>
                      <MenuItem onClick={() => onSendToConvert('eff')}>
                        {t('efmi.convertToEff', '发送到 EFF 转换工作台')}
                      </MenuItem>
                      <MenuItem onClick={() => onSendToConvert('bem')}>
                        {t('efmi.convertToBem', '转换为 BEM')}
                      </MenuItem>
                    </>
                  ) : item.ecosystem === 'eff' && item.path ? (
                    <MenuItem onClick={() => onSendToConvert('bem')}>
                      {t('library.convertToBem', '转换为 BEM')}
                    </MenuItem>
                  ) : hasBemOpts && onOpenBemOptions ? (
                    <MenuItem onClick={onOpenBemOptions}>
                      {t('bem.optionsBtn', '选项')}
                    </MenuItem>
                  ) : null}
                  {item.path ? (
                    <MenuItem onClick={onOpenDir}>
                      {t('library.openDir', '打开目录')}
                    </MenuItem>
                  ) : null}
                  {item.ecosystem === 'eff' && item.inActiveDir && onArchive ? (
                    <MenuItem onClick={onArchive}>
                      {t('library.archive', '归档')}
                    </MenuItem>
                  ) : null}
                  {onIgnore ? (
                    <MenuItem onClick={onIgnore}>
                      {t('library.ignoreAction', '不再管理（忽略）')}
                    </MenuItem>
                  ) : null}
                  <MenuItem onClick={onDelete}>
                    {t('library.deleteTitle', '删除模组')}
                  </MenuItem>
                </MenuList>
              ) : (
                <span />
              )}
            </MenuPopover>
          </Menu>
        </div>
      </div>
    </div>
  );
});
