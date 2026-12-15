import { useEffect, useRef, useState } from 'react';
import { Button, Dialog, DialogActions, DialogBody, DialogContent, DialogSurface, DialogTitle, Field, Input } from '@fluentui/react-components';
import { useTranslation } from 'react-i18next';
import { studioFileUrl } from '../../files/studioFileUrl';
import { useDownloadStore } from '../../stores/downloadStore';
import { downloadUrl, infoKey, type ModInfo } from './libraryModInfo';
import type { LibraryItem } from './libraryTypes';

interface Props {
  item: LibraryItem;
  onClose: () => void;
  onSave: (info: ModInfo, previousKey?: string) => Promise<void>;
}

async function makeCover(file: Blob) {
  const bitmap = await createImageBitmap(file);
  try {
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 1024 / bitmap.width, 1024 / bitmap.height);
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.getContext('2d')!.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/webp', 0.9);
  } finally {
    bitmap.close();
  }
}

export function ModInfoDialog({ item, onClose, onSave }: Props) {
  const { t } = useTranslation();
  const records = useDownloadStore((s) => s.records);
  const [name, setName] = useState(item.name);
  const [link, setLink] = useState(item.info?.url);
  const [cover, setCover] = useState(item.info?.cover);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const url = link ?? downloadUrl(item, Object.values(records));
  const valid = /^https:\/\/(?:www\.)?gamebanana\.com\/mods\/[1-9]\d*\/?(?:[?#]\S*)?$/i.test(url.trim());
  const preview = item.previewFull ?? item.preview;
  const image = cover ?? (preview && studioFileUrl(preview.rootId, preview.relativePath));

  async function selectImage(file: Blob) {
    setBusy(true);
    setError('');
    try {
      setCover(await makeCover(file));
    } catch {
      setError(t('library.invalidCover'));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    function paste(event: ClipboardEvent) {
      const file = Array.from(event.clipboardData?.files ?? []).find((f) => f.type.startsWith('image/'));
      if (file && !busy) {
        event.preventDefault();
        void selectImage(file);
      }
    }
    document.addEventListener('paste', paste);
    return () => document.removeEventListener('paste', paste);
  }, [busy, t]);

  async function save() {
    setBusy(true);
    try {
      await onSave({ key: infoKey(item), name: name.trim(), url: url.trim(), cover }, item.info?.key);
      onClose();
    } catch (err) {
      setError(String(err));
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(_, data) => { if (!data.open && !busy) onClose(); }}>
      <DialogSurface style={{ maxWidth: 480 }}>
        <DialogBody>
          <DialogTitle>{t('library.editInfo')}</DialogTitle>
          <DialogContent style={{ display: 'grid', gap: 14 }}>
            <Field label={t('library.colName')} required>
              <Input value={name} onChange={(_, d) => setName(d.value)} disabled={busy} />
            </Field>
            <Field label={t('library.gbLink')} validationMessage={url.trim() && !valid ? t('library.invalidGbLink') : undefined}>
              <div style={{ display: 'flex', gap: 8 }}>
                <Input style={{ flex: 1, minWidth: 0 }} aria-label={t('library.gbLink')} value={url}
                  placeholder="https://gamebanana.com/mods/…" disabled={busy}
                  onChange={(_, d) => setLink(d.value)} />
                <Button disabled={!valid} onClick={() => window.open(url.trim(), '_blank', 'noopener,noreferrer')}>
                  {t('library.openGbLink')}
                </Button>
              </div>
            </Field>
            <div style={{ display: 'flex', gap: 16, alignItems: 'center' }}>
              <button type="button" className="lib-cover" disabled={busy} aria-label={t('library.chooseCover')}
                onClick={() => fileInput.current?.click()} style={{ padding: 0, border: 0, width: 168, height: 126, borderRadius: 8, flexShrink: 0 }}>
                {image ? <img src={image} className="lib-cover-img" alt={t('library.colPreview')} />
                  : <div className="lib-cover-empty">{t('library.noPreview')}</div>}
              </button>
              <div style={{ display: 'grid', gap: 8, justifyItems: 'start' }}>
                <input hidden type="file" accept="image/*" ref={fileInput} onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = '';
                  if (file) void selectImage(file);
                }} />
                <Button disabled={busy} onClick={() => fileInput.current?.click()}>{t('library.chooseCover')}</Button>
                <span style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>{t('library.pasteCover')}</span>
                {cover && <Button appearance="subtle" disabled={busy} onClick={() => setCover(undefined)}>{t('library.restoreCover')}</Button>}
              </div>
            </div>
            {error && <div role="alert" style={{ color: 'var(--colorPaletteRedForeground1)' }}>{error}</div>}
          </DialogContent>
          <DialogActions>
            <Button disabled={busy} onClick={onClose}>{t('common.cancel')}</Button>
            <Button appearance="primary" onClick={save} disabled={busy || !name.trim() || (!!url.trim() && !valid)}>
              {t('common.save', '保存')}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}
