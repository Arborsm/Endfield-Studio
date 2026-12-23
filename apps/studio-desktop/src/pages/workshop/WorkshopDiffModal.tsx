/** Workshop INI Diff, Format 3 Validator, Save (Inplace / Copy / Logic) & Backup Restore Modal. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Input,
  Spinner,
  Text,
} from '@fluentui/react-components';
import { CloseIcon } from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type {
  WorkshopBackupInfo,
  WorkshopDiffPreview,
  WorkshopSpec,
} from './types';

export function WorkshopDiffModal({
  open,
  packageDir,
  spec,
  backups,
  onClose,
  onApplied,
  onRestored,
  onToast,
}: {
  open: boolean;
  packageDir: string;
  spec: WorkshopSpec;
  backups: WorkshopBackupInfo[];
  onClose: () => void;
  onApplied: (outputDir: string, mode: string) => void;
  onRestored: () => void;
  onToast: (msg: string) => void;
}) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<'inplace' | 'copy' | 'logic'>('inplace');
  const [backupLabel, setBackupLabel] = useState('');
  const [targetDir, setTargetDir] = useState('');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [preview, setPreview] = useState<WorkshopDiffPreview | null>(null);

  useEffect(() => {
    if (!open || !packageDir) return;
    let cancelled = false;
    setLoading(true);
    call('workshop.previewDiff', { packageDir, spec, mode })
      .then((res) => {
        if (!cancelled) setPreview(res as unknown as WorkshopDiffPreview);
      })
      .catch((err) => {
        if (!cancelled) onToast(String(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, packageDir, spec, mode, onToast]);

  const handleApply = async () => {
    if (!packageDir) return;
    setSaving(true);
    try {
      const res = (await call('workshop.apply', {
        packageDir,
        spec,
        mode,
        targetDir: targetDir.trim() || undefined,
        backupLabel: backupLabel.trim() || undefined,
      })) as { ok: boolean; outputDir: string; warnings?: string[] };
      if (res.ok) {
        onToast(
          mode === 'inplace'
            ? t('workshop.diff.savedInplace', '已保存并自动备份！切回游戏按 F10 热重载即可生效')
            : mode === 'logic'
              ? t('workshop.diff.savedLogic', '已导出独立 type=logic 全局逻辑包: {{dir}}', { dir: res.outputDir })
              : t('workshop.diff.savedCopy', '已另存为副本: {{dir}}', { dir: res.outputDir }),
        );
        onApplied(res.outputDir, mode);
        onClose();
      } else {
        onToast(t('workshop.diff.saveWarn', '已写入，但校验发现问题，请查看日志/Diff'));
      }
    } catch (err) {
      onToast(String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleRestore = async (snapId: string) => {
    setSaving(true);
    try {
      await call('workshop.restoreBackup', { packageDir, snapshotId: snapId });
      onToast(t('workshop.diff.restored', '已还原备份快照 {{id}}', { id: snapId }));
      onRestored();
      onClose();
    } catch (err) {
      onToast(String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(_e, d) => !d.open && onClose()}>
      <DialogSurface style={{ maxWidth: 820, width: '92vw' }}>
        <DialogBody>
          <DialogTitle
            action={<Button appearance="subtle" icon={<CloseIcon size={14} />} onClick={onClose} />}
          >
            {t('workshop.diff.title', '保存与 Format 3 静态校验 / INI Diff')}
          </DialogTitle>
          <DialogContent style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {/* Save Mode Selector */}
            <div className="ws-mode-cards">
              {(
                [
                  ['inplace', t('workshop.diff.modeInplace', '原地保存 (热重载)'), t('workshop.diff.modeInplaceHint', '自动创建快照备份，游戏按 F10 立即生效')],
                  ['copy', t('workshop.diff.modeCopy', '另存为副本'), t('workshop.diff.modeCopyHint', '复制整包到新目录，不改原 Mod')],
                  ['logic', t('workshop.diff.modeLogic', '导出独立 Logic 包'), t('workshop.diff.modeLogicHint', '生成 type=logic 全局功能包 (含 ClothProfile 物理)')],
                ] as const
              ).map(([m, title, hint]) => (
                <button
                  key={m}
                  type="button"
                  className="ws-mode-card"
                  data-active={mode === m ? '1' : undefined}
                  onClick={() => setMode(m)}
                >
                  <strong>{title}</strong>
                  <span>{hint}</span>
                </button>
              ))}
            </div>

            {mode === 'inplace' ? (
              <Input
                size="small"
                value={backupLabel}
                placeholder={t('workshop.diff.backupLabelPh', '可选：本次备份备注（例如：添加霓虹流光）')}
                onChange={(_e, d) => setBackupLabel(d.value)}
              />
            ) : (
              <Input
                size="small"
                value={targetDir}
                placeholder={t('workshop.diff.targetDirPh', '留空自动在同级目录生成输出文件夹')}
                onChange={(_e, d) => setTargetDir(d.value)}
              />
            )}

            {/* Validation Status */}
            {loading ? (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 0' }}>
                <Spinner size="small" />
                <Text size={200}>{t('workshop.diff.validating', '正在编译规则并执行 EFF Format 3 校验…')}</Text>
              </div>
            ) : preview ? (
              <>
                <div style={{ display: 'flex', alignItems: 'center', gap: 7, flexWrap: 'wrap' }}>
                  <StatusPill tone={preview.valid ? 'success' : 'error'}>
                    {preview.valid
                      ? t('workshop.diff.validOk', '✓ Format 3 校验通过')
                      : t('workshop.diff.validFail', '✗ 校验发现 {{n}} 项错误', { n: preview.errors.length })}
                  </StatusPill>
                  <StatusPill tone="info">
                    {t('workshop.diff.sections', '{{n}} 个工坊配置节', { n: preview.sectionCount })}
                  </StatusPill>
                  {preview.materialFilesPatched.length > 0 ? (
                    <StatusPill tone="accent">
                      {t('workshop.diff.matPatched', '修改 {{n}} 份材质', { n: preview.materialFilesPatched.length })}
                    </StatusPill>
                  ) : null}
                  {preview.estimatedVramMb > 0 ? (
                    <StatusPill tone="warning">
                      +{preview.estimatedVramMb} MB VRAM
                    </StatusPill>
                  ) : null}
                </div>

                {preview.errors.length > 0 ? (
                  <div className="studio-summary-error-box">
                    {preview.errors.map((err, i) => (
                      <div key={i} style={{ fontSize: 12, color: '#F87171' }}>• {err}</div>
                    ))}
                  </div>
                ) : null}

                {(preview.warnings?.length ?? 0) > 0 ? (
                  <div className="studio-summary-detail-box">
                    {preview.warnings!.map((w, i) => (
                      <div key={i} style={{ fontSize: 11.5, color: '#D97706' }}>⚠ {w}</div>
                    ))}
                  </div>
                ) : null}

                {/* Unified Diff */}
                <pre className="ws-diff-pre">
                  {preview.diff || t('workshop.diff.noChanges', '(mod.ini 无文本变更)')}
                </pre>
              </>
            ) : null}

            {/* Snapshots Restore Strip */}
            {backups.length > 0 && mode === 'inplace' ? (
              <div className="ws-card" style={{ padding: '8px 10px' }}>
                <strong style={{ fontSize: 11.5 }}>
                  {t('workshop.diff.snapshotsTitle', '历史备份快照 (点击回滚)')}
                </strong>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 4 }}>
                  {backups.slice(0, 6).map((b) => (
                    <Button
                      key={b.id}
                      size="small"
                      appearance="secondary"
                      disabled={saving}
                      onClick={() => void handleRestore(b.id)}
                    >
                      ↺ {b.label} ({b.id.slice(0, 15)})
                    </Button>
                  ))}
                </div>
              </div>
            ) : null}

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <Button appearance="secondary" onClick={onClose}>
                {t('common.cancel', '取消')}
              </Button>
              <Button
                appearance="primary"
                disabled={saving || loading || Boolean(preview && !preview.valid)}
                onClick={() => void handleApply()}
              >
                {saving
                  ? t('workshop.diff.saving', '正在写入与烘焙…')
                  : mode === 'inplace'
                    ? t('workshop.diff.applyInplace', '确认保存并备份')
                    : mode === 'logic'
                      ? t('workshop.diff.applyLogic', '导出独立 Logic 包')
                      : t('workshop.diff.applyCopy', '另存为副本')}
              </Button>
            </div>
          </DialogContent>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}
