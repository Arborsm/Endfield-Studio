/** Pre-flight release/export and package import impact review dialogs. */
import { useTranslation } from 'react-i18next';
import {
  Button,
  Dialog,
  DialogActions,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Text,
} from '@fluentui/react-components';
import {
  StatusPill,
  StudioCard,
  type PillTone,
} from '../../components/StudioPrimitives';
import type { TextureDraft, TexturePackage, TextureUpdate } from '../../rpc/schema';

const KIND_TONES: Record<string, PillTone> = {
  added: 'success',
  modified: 'info',
  removed: 'error',
  unchanged: 'neutral',
};

function UpdateImpact({ info }: { info: TexturePackage }) {
  const { t } = useTranslation();
  const prior = info.updateReview!;
  const kinds: Record<string, string> = {
    added: t('textures.review.added', '新增'),
    modified: t('textures.review.modified', '修改'),
    removed: t('textures.review.removed', '删除'),
    unchanged: t('textures.review.unchanged', '未变'),
  };

  function impact(row: TextureUpdate['progress'][number]) {
    if (row.effect === 'unknown') return t('textures.review.progressUnknown', '无法读取原进度');
    if (row.effect === 'detached')
      return t('textures.review.progressDetached', '绑定或同步组已移除，保留记录但不再使用');
    if (row.effect === 'removed')
      return t('textures.review.progressRemoved', '当前项 {{current}} 已删除，重新选择有效项', {
        current: row.current,
      });
    return row.before
      ? t('textures.review.progressMoved', '保留 {{current}} · 第 {{before}} 项 → 第 {{after}} 项', {
          current: row.current,
          before: row.before,
          after: row.after,
        })
      : t('textures.review.progressKept', '保留 {{current}} · 第 {{after}} 项', {
          current: row.current,
          after: row.after,
        });
  }

  return (
    <StudioCard tone="info" padding="11px 13px">
      <div className="tx-stack-sm">
        <div className="tx-row">
          <Text weight="semibold" size={300}>
            {t('textures.review.updateImpact', '更新影响')}
          </Text>
          <StatusPill tone={prior.active ? 'success' : 'neutral'}>
            {prior.active
              ? t('textures.review.keepEnabled', '保持启用')
              : t('textures.review.keepDisabled', '保持停用')}
          </StatusPill>
        </div>
        <div className="tx-row tx-muted tx-tabular" style={{ gap: 14 }}>
          <span>
            {t('textures.version', '版本')}：{prior.version || '—'} → {info.version || '—'}
          </span>
          <span>
            {t('textures.priority', '优先级')}：{prior.priority} → {info.priority}
          </span>
        </div>
        {prior.changes.length > 0 ? (
          <div className="tx-stack-sm">
            {prior.changes.map((c) => (
              <div key={c.id} className="tx-row" style={{ gap: 6 }}>
                <StatusPill tone={KIND_TONES[c.kind] ?? 'neutral'}>
                  {kinds[c.kind] ?? c.kind}
                </StatusPill>
                <span style={{ fontSize: 12.5 }}>
                  {c.previousName && c.previousName !== c.name ? `${c.previousName} → ` : ''}
                  {c.name}
                </span>
                <span className="tx-mono tx-muted">({c.id})</span>
              </div>
            ))}
          </div>
        ) : null}
        <div className="tx-stack-sm" style={{ marginTop: 4 }}>
          <span className="tx-field-label">
            {t('textures.review.savedProgress', '已保存的播放进度')}
          </span>
          {prior.progress.length ? (
            prior.progress.map((row) => (
              <div key={row.key} className="tx-muted">
                <strong style={{ color: 'var(--studio-text)' }}>{row.key}</strong> · {impact(row)}
              </div>
            ))
          ) : (
            <div className="tx-muted">
              {t('textures.review.noProgress', '未找到原包的播放记录')}
            </div>
          )}
        </div>
      </div>
    </StudioCard>
  );
}

export function ImportReview({
  info,
  conflicts,
  close,
}: {
  info: TexturePackage;
  conflicts: string[];
  close: (choice: 'update' | 'copy' | 'cancel') => void;
}) {
  const { t } = useTranslation();
  const blocked = info.conflicts?.some((c) => !c.winner);

  return (
    <Dialog
      open
      onOpenChange={(_, data) => {
        if (!data.open) close('cancel');
      }}
    >
      <DialogSurface className="tx-dialog-surface">
        <DialogBody>
          <DialogTitle>
            <div className="tx-row">
              <span>{t('textures.review.importSameId', '已安装同 ID 贴图包')}</span>
              <StatusPill tone="neutral">{info.id}</StatusPill>
            </div>
          </DialogTitle>
          <DialogContent className="tx-dialog-body">
            <div className="tx-review-scroll">
              <UpdateImpact info={info} />
              {conflicts.length > 0 ? (
                <StudioCard tone="warn" padding="10px 12px">
                  <div className="tx-dialog-list">
                    {conflicts.map((text, index) => (
                      <div key={index} className="tx-dialog-list-item">
                        {text}
                      </div>
                    ))}
                  </div>
                </StudioCard>
              ) : null}
              <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                {t(
                  'textures.review.saveAsCopyNote',
                  '另存为新包会分配新的 ID，副本默认停用且不继承原包播放进度。',
                )}
              </Text>
            </div>
          </DialogContent>
          <DialogActions>
            <Button onClick={() => close('cancel')}>{t('common.cancel', '取消')}</Button>
            <Button onClick={() => close('copy')}>
              {t('textures.review.saveAsCopy', '另存为新包')}
            </Button>
            <Button appearance="primary" disabled={blocked} onClick={() => close('update')}>
              {t('textures.review.updateExisting', '更新现有包')}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export function ReleaseReview({
  draft,
  info,
  deploy,
  update,
  conflicts,
  close,
}: {
  draft: TextureDraft;
  info: TexturePackage;
  deploy: boolean;
  update: boolean;
  conflicts: string[];
  close: (confirmed: boolean) => void;
}) {
  const { t } = useTranslation();
  const fits: Record<string, string> = {
    contain: t('textures.fit.containShort', '等比留边'),
    crop: t('textures.fit.crop', '等比裁切'),
    stretch: t('textures.fit.stretch', '拉伸'),
  };
  const excluded = draft.rows.filter((row) => row.excluded);
  const action = deploy
    ? update
      ? t('textures.review.actionUpdate', '更新现有包')
      : t('textures.review.actionPublish', '发布到游戏')
    : t('textures.review.actionExport', '导出贴图包');
  const blocked = info.conflicts?.some((c) => !c.winner && (deploy || c.source === draft.id));

  return (
    <Dialog
      open
      onOpenChange={(_, data) => {
        if (!data.open) close(false);
      }}
    >
      <DialogSurface className="tx-dialog-surface">
        <DialogBody>
          <DialogTitle>
            <div className="tx-row">
              <span>
                {draft.name} · {excluded.length ? t('textures.review.partialPrefix', '部分') : ''}
                {action}
              </span>
            </div>
          </DialogTitle>
          <DialogContent className="tx-dialog-body">
            <div className="tx-row">
              <StatusPill tone="info">
                {t('textures.review.targetCount', '{{count}} 个目标', { count: info.rules.length })}
              </StatusPill>
              {excluded.length > 0 ? (
                <StatusPill tone="warning">
                  {t('textures.review.excludedCount', '排除 {{count}} 项', {
                    count: excluded.length,
                  })}
                </StatusPill>
              ) : null}
              {blocked ? (
                <StatusPill tone="error">
                  {t('textures.review.conflictBlocked', '存在未决同级冲突')}
                </StatusPill>
              ) : null}
            </div>

            <div className="tx-review-scroll">
              {deploy && info.updateReview ? <UpdateImpact info={info} /> : null}

              {conflicts.length > 0 ? (
                <StudioCard tone="warn" padding="10px 12px">
                  <div className="tx-dialog-list">
                    {conflicts.map((text, index) => (
                      <div key={index} className="tx-dialog-list-item">
                        {text}
                      </div>
                    ))}
                  </div>
                </StudioCard>
              ) : null}

              {info.rules.map((binding, index) => {
                const rule = draft.rules[index];
                if (!rule) return null;
                const fixed = binding.fixed_item;
                const original = fixed === '@original';
                const frames = fixed ? rule.frames.filter((f) => f.id === fixed) : rule.frames;
                return (
                  <details key={rule.id} className="tx-review-rule" open={!!fixed}>
                    <summary>
                      <span>{rule.name}</span>
                      <StatusPill tone="neutral">
                        {rule.width} × {rule.height}
                      </StatusPill>
                      <StatusPill tone={rule.scope === 'control' ? 'info' : 'warning'}>
                        {rule.scope === 'control'
                          ? rule.control || t('textures.scopeControl', '单控件')
                          : t('textures.scopeAll', '所有匹配位置')}
                      </StatusPill>
                      <span className="tx-spacer" />
                      <StatusPill tone={original ? 'neutral' : 'success'}>
                        {original
                          ? t('textures.review.fallbackOriginal', '回退原图')
                          : fixed
                            ? t('textures.review.fixedSingle', '固定单图')
                            : t('textures.review.itemCount', '{{count}} 项', {
                                count: binding.files.length,
                              })}
                      </StatusPill>
                    </summary>
                    <div className="tx-review-frame-list">
                      {frames.map((f) => (
                        <div key={f.id}>
                          {f.original
                            ? t('textures.useOriginal', '使用原图')
                            : `${f.name} · ${f.width} × ${f.height} → ${fits[f.fit ?? 'contain']}`}
                          {f.region ? ` · ${t('textures.review.regionPicked', '已框选区域')}` : ''}
                        </div>
                      ))}
                    </div>
                  </details>
                );
              })}

              {excluded.length > 0 ? (
                <StudioCard tone="warn" padding="10px 12px">
                  <div className="tx-stack-sm">
                    <Text weight="semibold" size={200}>
                      {t('textures.review.excludedHeading', '以下素材不会导出')}
                    </Text>
                    {excluded.map((row) => (
                      <div key={row.id} className="tx-muted">
                        <strong style={{ color: 'var(--studio-text)' }}>{row.name}</strong> ·{' '}
                        {row.error === 'missing'
                          ? t('textures.err.missing', '缺少文件')
                          : row.error === 'shader'
                            ? t('textures.err.shader', '自定义着色器')
                            : row.error || t('textures.err.userExcluded', '用户排除')}
                        {row.ini ? ` · ${row.ini}${row.line ? `:${row.line}` : ''}` : ''}
                      </div>
                    ))}
                  </div>
                </StudioCard>
              ) : null}
            </div>
          </DialogContent>
          <DialogActions>
            <Button onClick={() => close(false)}>
              {t('textures.review.backToEdit', '返回编辑')}
            </Button>
            <Button appearance="primary" disabled={blocked} onClick={() => close(true)}>
              {t('textures.review.confirmAction', '确认{{partial}}{{action}}', {
                partial: excluded.length ? t('textures.review.partialPrefix', '部分') : '',
                action,
              })}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}
