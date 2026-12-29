/** Native Fluent dialogs replacing browser confirm()/prompt() across the Texture Workshop. */
import { useEffect, useMemo, useState, type ReactNode } from 'react';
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
  Text,
} from '@fluentui/react-components';
import { StatusPill, StudioCard, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';

export interface ConfirmDialogState {
  title: string;
  description: ReactNode;
  details?: string[];
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: 'default' | 'warn';
  onConfirm: () => void | Promise<void>;
}

export function ConfirmDialog({
  state,
  onClose,
}: {
  state: ConfirmDialogState | null;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  return (
    <Dialog
      open={Boolean(state)}
      onOpenChange={(_, data) => {
        if (!data.open) onClose();
      }}
    >
      <DialogSurface className="tx-dialog-surface">
        <DialogBody>
          <DialogTitle>{state?.title}</DialogTitle>
          <DialogContent className="tx-dialog-body">
            <Text size={300} block style={{ lineHeight: 1.55 }}>
              {state?.description}
            </Text>
            {state?.details && state.details.length > 0 ? (
              <StudioCard tone={state.tone === 'warn' ? 'warn' : 'info'} padding="10px 12px">
                <div className="tx-dialog-list">
                  {state.details.map((line, i) => (
                    <div key={i} className="tx-dialog-list-item">
                      {line}
                    </div>
                  ))}
                </div>
              </StudioCard>
            ) : null}
          </DialogContent>
          <DialogActions>
            <Button onClick={onClose}>
              {state?.cancelLabel ?? t('common.cancel', '取消')}
            </Button>
            <Button
              appearance="primary"
              onClick={() => {
                const action = state?.onConfirm;
                onClose();
                if (action) void action();
              }}
            >
              {state?.confirmLabel ?? t('common.confirm', '确认')}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export function PriorityDialog({
  open,
  packageName,
  initialPriority,
  onClose,
  onSubmit,
}: {
  open: boolean;
  packageName: string;
  initialPriority: number;
  onClose: () => void;
  onSubmit: (priority: number) => void;
}) {
  const { t } = useTranslation();
  const [value, setValue] = useState(String(initialPriority));

  useEffect(() => {
    if (open) setValue(String(initialPriority));
  }, [open, initialPriority]);

  const parsed = Number(value.trim());
  const valid = value.trim() !== '' && Number.isFinite(parsed) && Number.isInteger(parsed);

  const submit = () => {
    if (!valid) return;
    onSubmit(parsed);
    onClose();
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(_, data) => {
        if (!data.open) onClose();
      }}
    >
      <DialogSurface className="tx-dialog-surface tx-dialog-sm">
        <DialogBody>
          <DialogTitle>
            {t('textures.priorityTitle', '调整包优先级')}
          </DialogTitle>
          <DialogContent className="tx-dialog-body">
            <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
              {t(
                'textures.priorityDesc',
                '正在调整「{{name}}」。多个贴图包覆盖同一目标时，优先级数字更大的包生效。',
                { name: packageName },
              )}
            </Text>
            <div className="tx-field">
              <label className="tx-field-label" htmlFor="tx-priority-input">
                {t('textures.priorityLabel', '优先级（整数）')}
              </label>
              <Input
                id="tx-priority-input"
                type="number"
                step={1}
                value={value}
                onChange={(_, data) => setValue(data.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') submit();
                }}
              />
              {!valid ? (
                <Text size={200} className="tx-error-text">
                  {t('textures.priorityInvalid', '请输入有效的整数值。')}
                </Text>
              ) : null}
            </div>
          </DialogContent>
          <DialogActions>
            <Button onClick={onClose}>{t('common.cancel', '取消')}</Button>
            <Button appearance="primary" disabled={!valid} onClick={submit}>
              {t('common.confirm', '确认')}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

interface ScannedModelOption {
  folder: string;
  label: string;
  active: boolean;
}

export function LinkModelDialog({
  open,
  packageName,
  linkedModel,
  onClose,
  onSubmit,
}: {
  open: boolean;
  packageName: string;
  linkedModel?: string;
  onClose: () => void;
  onSubmit: (model: string) => void;
}) {
  const { t } = useTranslation();
  const [loading, setLoading] = useState(false);
  const [models, setModels] = useState<ScannedModelOption[]>([]);
  const [selected, setSelected] = useState('');
  const [manual, setManual] = useState('');
  const [scanError, setScanError] = useState('');

  useEffect(() => {
    if (!open || linkedModel) return;
    let alive = true;
    setLoading(true);
    setScanError('');
    setSelected('');
    setManual('');
    void call('library.scan', {})
      .then((res) => {
        if (!alive) return;
        const map = new Map<string, ScannedModelOption>();
        for (const entry of res.entries ?? []) {
          if (!entry.folder_name || map.has(entry.folder_name)) continue;
          const charName = entry.char_display || '';
          map.set(entry.folder_name, {
            folder: entry.folder_name,
            label: charName
              ? `${entry.folder_name} · ${charName}`
              : entry.folder_name,
            active: Boolean(entry.in_mods),
          });
        }
        setModels(Array.from(map.values()).sort((a, b) => a.folder.localeCompare(b.folder)));
      })
      .catch((err) => {
        if (alive) setScanError(String(err));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [open, linkedModel]);

  const options = useMemo(
    () =>
      models.map((m) => ({
        value: m.folder,
        label: `${m.label} (${m.active ? t('textures.enabled', '已启用') : t('textures.disabled', '已停用')})`,
      })),
    [models, t],
  );

  const targetModel = (selected || manual).trim();

  return (
    <Dialog
      open={open}
      onOpenChange={(_, data) => {
        if (!data.open) onClose();
      }}
    >
      <DialogSurface className="tx-dialog-surface tx-dialog-sm">
        <DialogBody>
          <DialogTitle>
            {linkedModel
              ? t('textures.unlinkModelTitle', '解除模型联动')
              : t('textures.linkModelTitle', '关联 EFF 模型')}
          </DialogTitle>
          <DialogContent className="tx-dialog-body">
            {linkedModel ? (
              <>
                <Text size={300} block style={{ lineHeight: 1.55 }}>
                  {t(
                    'textures.unlinkModelDesc',
                    '确认解除贴图包「{{pkg}}」与模型「{{model}}」的联动？解除后两个包均会保留当前启停状态。',
                    { pkg: packageName, model: linkedModel },
                  )}
                </Text>
                <div className="tx-inline-meta">
                  <StatusPill tone="info">{linkedModel}</StatusPill>
                </div>
              </>
            ) : (
              <>
                <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                  {t(
                    'textures.linkModelDesc',
                    '为「{{pkg}}」关联 EFF 模型目录。在模组库或贴图页启停其中任意一方时将联动切换。',
                    { pkg: packageName },
                  )}
                </Text>
                {loading ? (
                  <div className="tx-loading-inline">
                    <Spinner size="tiny" />
                    <Text size={200}>{t('textures.loadingModels', '正在读取本地 EFF 模组列表…')}</Text>
                  </div>
                ) : options.length > 0 ? (
                  <div className="tx-field">
                    <span className="tx-field-label">
                      {t('textures.selectModelLabel', '从本地模组库选择')}
                    </span>
                    <StudioSelect
                      value={selected}
                      onChange={setSelected}
                      options={options}
                      placeholder={t('textures.selectModelPlaceholder', '选择 EFF 模型目录…')}
                      searchable
                      size="medium"
                    />
                  </div>
                ) : null}
                {scanError ? (
                  <Text size={200} className="tx-error-text">
                    {scanError}
                  </Text>
                ) : null}
                <div className="tx-field">
                  <label className="tx-field-label" htmlFor="tx-manual-model">
                    {options.length > 0
                      ? t('textures.manualModelOptional', '或手动输入目录名')
                      : t('textures.manualModelLabel', 'EFF 模型目录名')}
                  </label>
                  <Input
                    id="tx-manual-model"
                    value={manual}
                    placeholder={t('textures.manualModelPlaceholder', '例如：Endministrator_Dress')}
                    onChange={(_, data) => {
                      setManual(data.value);
                      if (data.value.trim()) setSelected('');
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && targetModel) {
                        onSubmit(targetModel);
                        onClose();
                      }
                    }}
                  />
                </div>
              </>
            )}
          </DialogContent>
          <DialogActions>
            <Button onClick={onClose}>{t('common.cancel', '取消')}</Button>
            {linkedModel ? (
              <Button
                appearance="primary"
                onClick={() => {
                  onSubmit('');
                  onClose();
                }}
              >
                {t('textures.confirmUnlink', '解除联动')}
              </Button>
            ) : (
              <Button
                appearance="primary"
                disabled={!targetModel}
                onClick={() => {
                  onSubmit(targetModel);
                  onClose();
                }}
              >
                {t('textures.confirmLink', '确认关联')}
              </Button>
            )}
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}
