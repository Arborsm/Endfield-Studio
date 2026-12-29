/** EFF Mod Library header button to link/unlink a model with an installed UI texture package. */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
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
import { LinkIcon } from '../../components/Icons';
import { StatusPill, StudioCard, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { TexturePackage } from '../../rpc/schema';

export function TextureLinkButton({ model }: { model: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [packages, setPackages] = useState<TexturePackage[]>([]);
  const [choice, setChoice] = useState('');

  const existing = packages.find((p) => p.linkedModel === model);

  async function inspect() {
    setOpen(true);
    setBusy(true);
    setError('');
    setChoice('');
    setPackages([]);
    try {
      const list = await call('textures.list');
      setPackages(
        list.packages.filter(
          (p) => p.active !== null && !p.error && (!p.linkedModel || p.linkedModel === model),
        ),
      );
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    setBusy(true);
    setError('');
    try {
      await call('textures.package', {
        id: existing?.id || choice,
        model: existing ? '' : model,
      });
      setOpen(false);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  const options = useMemo(
    () =>
      packages.map((p) => ({
        value: p.id,
        label: `${p.name} · ${p.active ? t('textures.enabled', '已启用') : t('textures.disabled', '已停用')}`,
        title: p.id,
      })),
    [packages, t],
  );

  return (
    <>
      <button type="button" className="lib-head-btn" onClick={() => void inspect()}>
        <LinkIcon size={13} />
        <span>{t('library.textureLink', '贴图联动')}</span>
      </button>
      <Dialog
        open={open}
        onOpenChange={(_, data) => {
          if (!busy) setOpen(data.open);
        }}
      >
        <DialogSurface style={{ width: 'min(480px, 90vw)', maxWidth: 'min(480px, 90vw)' }}>
          <DialogBody>
            <DialogTitle>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span>{t('library.textureLink', '贴图联动')}</span>
                <StatusPill tone="neutral">{model}</StatusPill>
              </div>
            </DialogTitle>
            <DialogContent style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              {busy ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 0' }}>
                  <Spinner size="tiny" />
                  <Text size={200}>{t('textures.loadingPackages', '正在读取贴图包列表…')}</Text>
                </div>
              ) : existing ? (
                <StudioCard tone="info" padding="10px 12px">
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <Text weight="semibold" size={300}>
                        {existing.name}
                      </Text>
                      <StatusPill tone={existing.active ? 'success' : 'neutral'}>
                        {existing.active
                          ? t('textures.enabled', '已启用')
                          : t('textures.disabled', '已停用')}
                      </StatusPill>
                    </div>
                    <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                      {t(
                        'library.textureLinkExistingDesc',
                        '当前已与该贴图包关联。解除后两个包均会保留各自当前启停状态。',
                      )}
                    </Text>
                  </div>
                </StudioCard>
              ) : packages.length ? (
                <>
                  <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                    {t(
                      'library.textureLinkSelectDesc',
                      '从模组库或贴图页启停其中任意一方时联动切换。建立关联不会立即移动文件。',
                    )}
                  </Text>
                  <StudioSelect
                    ariaLabel={t('library.textureLinkSelectLabel', '选择关联贴图包')}
                    value={choice}
                    options={options}
                    placeholder={t('library.textureLinkPlaceholder', '选择可关联的贴图包…')}
                    onChange={setChoice}
                    size="medium"
                  />
                </>
              ) : !error ? (
                <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                  {t(
                    'library.textureLinkEmpty',
                    '没有可关联的贴图包，请先在「贴图」页发布或导入贴图包。',
                  )}
                </Text>
              ) : null}
              {error ? (
                <StudioCard tone="warn" padding="8px 10px">
                  <Text size={200} role="alert">
                    {error}
                  </Text>
                </StudioCard>
              ) : null}
            </DialogContent>
            <DialogActions>
              <Button disabled={busy} onClick={() => setOpen(false)}>
                {t('common.cancel', '取消')}
              </Button>
              <Button
                appearance="primary"
                disabled={busy || (!choice && !existing)}
                onClick={() => void save()}
              >
                {existing
                  ? t('textures.confirmUnlink', '解除联动')
                  : t('textures.confirmLink', '确认关联')}
              </Button>
            </DialogActions>
          </DialogBody>
        </DialogSurface>
      </Dialog>
    </>
  );
}
