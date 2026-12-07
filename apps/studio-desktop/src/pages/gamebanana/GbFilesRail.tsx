/** Pinned right rail of GameBanana detail: submitter metadata card and file download/deploy cards. */
import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import {
  Button,
  makeStyles,
  Menu,
  MenuItem,
  MenuList,
  MenuPopover,
  MenuTrigger,
  SplitButton,
  Text,
  type MenuButtonProps,
} from '@fluentui/react-components';
import { CloseIcon, DownloadIcon } from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import type { GbDetailRecord, GbFileRecord } from '../../rpc/schema';
import { isEcosystemEnabled, useAppStore } from '../../stores/appStore';
import {
  cancelDownload,
  completionMessage,
  formatBytes,
  formatEta,
  formatSpeed,
  isActiveStatus,
  recordForFile,
  redeployDownload,
  startDownload,
  useDownloadStore,
  type DeployTarget,
  type DownloadRecord,
} from '../../stores/downloadStore';
import { fmtGbDate, GbAvatar } from './GbAvatar';

const useStyles = makeStyles({
  rail: {
    width: '312px',
    flexShrink: 0,
    minHeight: 0,
    overflowY: 'auto',
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
    paddingRight: '2px',
  },
  railCard: {
    backgroundColor: 'var(--studio-card-bg)',
    border: '1px solid var(--studio-border)',
    borderRadius: '10px',
    padding: '11px 13px',
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
  },
  railLabel: {
    fontSize: '11px',
    fontWeight: 700,
    color: 'var(--studio-text-muted)',
    letterSpacing: '0.03em',
  },
  authorRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '9px',
  },
  metaGrid: {
    display: 'grid',
    gridTemplateColumns: '1fr 1fr',
    gap: '5px 10px',
    fontSize: '11.5px',
  },
  metaKey: {
    color: 'var(--studio-text-muted)',
  },
  fileCard: {
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
    padding: '9px 11px',
    borderRadius: '8px',
    border: '1px solid var(--studio-border)',
    backgroundColor: 'var(--studio-card-subtle)',
  },
  fileName: {
    fontWeight: 600,
    fontSize: '12px',
    wordBreak: 'break-all',
    lineHeight: 1.35,
  },
  fileMeta: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    flexWrap: 'wrap',
    fontSize: '11px',
    color: 'var(--studio-text-muted)',
  },
  fileCaption: {
    fontSize: '11.5px',
    color: 'var(--studio-text-muted)',
    whiteSpace: 'pre-wrap',
    lineHeight: 1.5,
    borderTop: '1px solid var(--studio-border)',
    paddingTop: '6px',
  },
  progressOuter: {
    height: '5px',
    borderRadius: '3px',
    backgroundColor: 'var(--studio-card-bg)',
    overflow: 'hidden',
  },
  progressInner: {
    height: '100%',
    borderRadius: '3px',
    backgroundColor: 'var(--studio-gold)',
    transition: 'width 0.25s ease',
  },
});

function dlStateText(
  rec: DownloadRecord,
  pct: number | null,
  t: TFunction<'translation', undefined>,
): string {
  if (rec.status === 'queued') {
    return t('gb.dl.queued', '排队中');
  }
  if (rec.status === 'verifying') {
    return t('gb.dl.verifying', '校验中');
  }
  if (rec.status === 'processing') {
    return t('gb.dl.processing', '处理中');
  }
  const parts: string[] = [];
  parts.push(pct == null ? formatBytes(rec.bytes) : `${pct}%`);
  if (rec.speed) {
    parts.push(formatSpeed(rec.speed));
  }
  const eta = formatEta(rec);
  if (eta) {
    parts.push(eta);
  }
  return parts.join(' · ');
}

function GbFileCard({
  modId,
  modName,
  file,
}: {
  modId: number;
  modName: string;
  file: GbFileRecord;
}) {
  const styles = useStyles();
  const { t } = useTranslation();
  const activeEcosystem = useAppStore((s) => s.activeEcosystem);
  const records = useDownloadStore((s) => s.records);
  const rec = recordForFile(records, modId, file.id, file.file);
  const active = rec && isActiveStatus(rec.status);
  const pct =
    rec && rec.total
      ? Math.min(100, Math.round((rec.bytes / rec.total) * 100))
      : rec?.bytes
        ? null
        : 0;

  const settings = useAppStore((s) => s.settings);
  const efmiEnabled = isEcosystemEnabled(settings, 'efmi');
  const bemEnabled = isEcosystemEnabled(settings, 'bem');
  const isBemFile = file.file.toLowerCase().endsWith('.bem');
  const defaultTarget: DeployTarget =
    isBemFile && bemEnabled
      ? 'bem'
      : activeEcosystem === 'efmi' && efmiEnabled
        ? 'efmi'
        : activeEcosystem === 'bem' && bemEnabled
          ? 'bem'
          : 'eff';
  const triggerDeploy = (target: DeployTarget) =>
    void startDownload({
      downloadUrl: file.downloadUrl,
      file: file.file,
      md5: file.md5,
      modId,
      modName,
      fileId: file.id,
      targetEcosystem: target,
    });

  const targetLabel = (target: DeployTarget) => {
    if (target === 'efmi') {
      return t('gb.deployToEfmi', '部署到 EFMI');
    }
    if (target === 'eff') {
      return t('gb.deployToEff', '部署到 EFF');
    }
    if (target === 'bem') {
      return t('gb.deployToBem', '部署到 BEM');
    }
    return t('gb.downloadOnly', '仅下载保存');
  };

  const doneNotice = rec?.status === 'done' ? completionMessage(rec) : null;

  return (
    <div className={styles.fileCard}>
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8 }}>
        <span className={styles.fileName} style={{ flex: 1 }}>
          {file.file}
        </span>
        {isBemFile ? <StatusPill tone="accent">BEM</StatusPill> : null}
        {file.version ? <StatusPill tone="accent">v{file.version}</StatusPill> : null}
      </div>
      <div className={styles.fileMeta}>
        <span>{formatBytes(file.size)}</span>
        {file.dateAdded ? <span>{fmtGbDate(file.dateAdded)}</span> : null}
        {file.downloads != null ? <span>↓ {file.downloads}</span> : null}
        {file.avResult === 'clean' ? (
          <StatusPill
            tone="success"
            title={t('gb.detail.avClean', '已通过 GameBanana 病毒扫描')}
          >
            {t('gb.detail.scanClean', '扫描通过')}
          </StatusPill>
        ) : null}
        {file.archived ? (
          <StatusPill tone="neutral">{t('gb.detail.archived', '已归档')}</StatusPill>
        ) : null}
      </div>
      {active && rec ? (
        <>
          <div className={styles.progressOuter}>
            <div
              className={styles.progressInner}
              style={{
                width: pct == null ? '100%' : `${pct}%`,
                opacity: pct == null ? 0.35 : 1,
              }}
            />
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Text size={100} style={{ flex: 1, color: 'var(--studio-text-muted)' }}>
              {dlStateText(rec, pct, t)}
            </Text>
            <Button
              size="small"
              appearance="subtle"
              icon={<CloseIcon size={11} />}
              onClick={() => void cancelDownload(rec.id)}
            >
              {t('gb.dl.cancel', '取消')}
            </Button>
          </div>
        </>
      ) : (
        <Menu positioning="below-end">
          <MenuTrigger disableButtonEnhancement>
            {(triggerProps: MenuButtonProps) => (
              <SplitButton
                size="small"
                appearance="primary"
                icon={<DownloadIcon size={13} />}
                menuButton={triggerProps}
                primaryActionButton={{ onClick: () => triggerDeploy(defaultTarget) }}
                style={{ width: '100%' }}
              >
                {targetLabel(defaultTarget)}
              </SplitButton>
            )}
          </MenuTrigger>
          <MenuPopover>
            <MenuList>
              <MenuItem onClick={() => triggerDeploy('eff')}>
                {t('gb.deployToEff', '部署到 EFF')}
              </MenuItem>
              {efmiEnabled ? (
                <MenuItem onClick={() => triggerDeploy('efmi')}>
                  {t('gb.deployToEfmi', '部署到 EFMI')} ({t('eco.experimental', '实验中')})
                </MenuItem>
              ) : null}
              {bemEnabled ? (
                <MenuItem onClick={() => triggerDeploy('bem')}>
                  {t('gb.deployToBem', '部署到 BEM')} ({t('eco.experimental', '实验中')})
                </MenuItem>
              ) : null}
              <MenuItem onClick={() => triggerDeploy('none')}>
                {t('gb.downloadOnly', '仅下载保存')}
              </MenuItem>
            </MenuList>
          </MenuPopover>
        </Menu>
      )}
      {doneNotice ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <Text
            size={100}
            style={{
              color:
                doneNotice.tone === 'warning'
                  ? 'var(--pill-warn-fg, #F59E0B)'
                  : 'var(--studio-text-muted)',
            }}
          >
            {doneNotice.message}
          </Text>
          {rec?.deployState === 'failed_fallback_ready' && rec.id ? (
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {rec.kind === 'efmi' ? (
                <Button
                  size="small"
                  appearance="secondary"
                  onClick={() => void redeployDownload(rec.id, 'efmi')}
                >
                  {t('gb.fallbackDeployEfmi', '改部署到 EFMI 原版')}
                </Button>
              ) : null}
              {rec.kind === 'eff' ? (
                <Button
                  size="small"
                  appearance="secondary"
                  onClick={() => void redeployDownload(rec.id, 'eff')}
                >
                  {t('gb.deployToEff', '部署到 EFF')}
                </Button>
              ) : null}
              {rec.kind === 'bem' || rec.kind === 'bem_bundle' ? (
                <Button
                  size="small"
                  appearance="secondary"
                  onClick={() => void redeployDownload(rec.id, 'bem')}
                >
                  {t('gb.deployToBem', '部署到 BEM')}
                </Button>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
      {rec?.status === 'error' ? (
        <Text size={100} style={{ color: 'var(--pill-err-fg)' }}>
          {rec.error}
        </Text>
      ) : null}
      {file.description ? (
        <div className={styles.fileCaption}>{file.description}</div>
      ) : null}
    </div>
  );
}

export function GbDetailRail({ detail }: { detail: GbDetailRecord }) {
  const styles = useStyles();
  const { t } = useTranslation();

  return (
    <aside className={styles.rail}>
      <div className={styles.railCard}>
        <div className={styles.authorRow}>
          <GbAvatar url={detail.submitterAvatar} name={detail.submitter} size={32} />
          <div style={{ flex: 1, minWidth: 0 }}>
            <Text
              size={200}
              weight="semibold"
              style={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis' }}
            >
              {detail.submitter || '—'}
            </Text>
            <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
              {detail.category}
            </Text>
          </div>
        </div>
        <div className={styles.metaGrid}>
          <span className={styles.metaKey}>{t('gb.detail.metaPublished', '发布')}</span>
          <span>{fmtGbDate(detail.dateAdded) || '—'}</span>
          <span className={styles.metaKey}>{t('gb.detail.metaUpdated', '更新')}</span>
          <span>{fmtGbDate(detail.dateModified) || '—'}</span>
          <span className={styles.metaKey}>{t('gb.detail.metaVersion', '版本')}</span>
          <span>{detail.version || '—'}</span>
          <span className={styles.metaKey}>{t('gb.detail.metaLikes', '点赞')}</span>
          <span>{detail.likes ?? 0}</span>
          <span className={styles.metaKey}>{t('gb.detail.metaDownloads', '下载')}</span>
          <span>{detail.downloads ?? 0}</span>
          <span className={styles.metaKey}>{t('gb.detail.metaViews', '浏览')}</span>
          <span>{detail.views ?? 0}</span>
        </div>
      </div>

      <div className={styles.railCard}>
        <span className={styles.railLabel}>
          {t('gb.detail.tabFiles', '文件')} ({detail.files.length})
        </span>
        {detail.files.length === 0 ? (
          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
            {t('gb.noFiles')}
          </Text>
        ) : (
          detail.files.map((f) => (
            <GbFileCard key={f.id} modId={detail.id} modName={detail.name} file={f} />
          ))
        )}
      </div>
    </aside>
  );
}
