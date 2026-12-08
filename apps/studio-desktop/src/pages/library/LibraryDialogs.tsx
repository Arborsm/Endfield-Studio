/**
 * Delete confirmation and cover-lightbox dialogs for the Unified Mod Library.
 */
import { useTranslation } from 'react-i18next';
import {
  Button,
  Dialog,
  DialogActions,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
} from '@fluentui/react-components';
import type { EcosystemId } from '../../ecosystems/types';
import type { LibraryItem } from './libraryTypes';

export interface LibraryDeleteDialogProps {
  ecosystem: EcosystemId;
  target: LibraryItem | null;
  onCancel: () => void;
  onConfirm: () => void;
}

export function LibraryDeleteDialog({
  ecosystem,
  target,
  onCancel,
  onConfirm,
}: LibraryDeleteDialogProps) {
  const { t } = useTranslation();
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
          <DialogTitle>{t('library.deleteTitle', '删除模组')}</DialogTitle>
          <DialogContent>
            {ecosystem === 'eff' ? (
              <>
                {t('library.deleteConfirm', '永久删除该模组文件夹？此操作无法撤销。')}
                <br />
                <strong>{target?.name}</strong>
              </>
            ) : (
              t('library.deleteConfirmBody', '将永久删除 {{name}}，此操作不可撤销。', {
                name: target?.name ?? '',
              })
            )}
          </DialogContent>
          <DialogActions>
            <Button appearance="secondary" onClick={onCancel}>
              {t('common.cancel', '取消')}
            </Button>
            <Button appearance="primary" onClick={onConfirm}>
              {t('library.deleteTitle', '删除模组')}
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
