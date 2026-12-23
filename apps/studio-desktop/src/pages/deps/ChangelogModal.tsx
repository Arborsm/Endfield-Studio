/**
 * Full Version Changelog History Modal:
 * Fetches all parsed CHANGELOG.md versions via `app.changelog` and renders them with
 * `MarkdownView` in a crisp 2-pane studio reader (left version rail + right Markdown pane).
 * When an incoming remote/simulated update exists, pins it at the top for side-by-side review.
 */
import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Spinner,
  Text,
} from '@fluentui/react-components';
import { CloseIcon, ExternalLinkIcon } from '../../components/Icons';
import { MarkdownView } from '../../components/MarkdownView';
import { StatusPill } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { ChangelogEntry, ModuleUpdateInfo } from '../../rpc/schema';

interface DisplayVersion extends ChangelogEntry {
  key: string;
  isCurrent?: boolean;
  isIncoming?: boolean;
  isSimulated?: boolean;
  releaseUrl?: string;
}

function normVer(v: string): string {
  return v.trim().replace(/^v/i, '').toLowerCase();
}

export function ChangelogModal({
  open,
  onClose,
  incomingUpdate,
}: {
  open: boolean;
  onClose: () => void;
  incomingUpdate?: ModuleUpdateInfo | null;
}) {
  const { t } = useTranslation();
  const [loading, setLoading] = useState(false);
  const [currentVersion, setCurrentVersion] = useState('');
  const [sections, setSections] = useState<ChangelogEntry[]>([]);
  const [error, setError] = useState('');
  const [selectedKey, setSelectedKey] = useState('');

  useEffect(() => {
    if (!open) return;
    let active = true;
    setLoading(true);
    setError('');
    call('app.changelog')
      .then((res) => {
        if (!active) return;
        setCurrentVersion(res.currentVersion || '');
        setSections(res.sections ?? []);
      })
      .catch((err) => {
        if (active) setError(String(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open]);

  const versions = useMemo<DisplayVersion[]>(() => {
    const out: DisplayVersion[] = [];
    const curNorm = normVer(currentVersion);
    const incVer = incomingUpdate?.has_update && incomingUpdate.notes
      ? String(incomingUpdate.remote_version || '').trim()
      : '';

    if (incVer && incomingUpdate?.notes) {
      out.push({
        key: `incoming:${incVer}`,
        version: incVer.replace(/^v/i, ''),
        date: incomingUpdate.simulated
          ? t('deps.simulatedBadge', '模拟演练')
          : t('deps.changelogIncoming', '待更新'),
        body: incomingUpdate.notes,
        isIncoming: true,
        isSimulated: Boolean(incomingUpdate.simulated),
        releaseUrl: incomingUpdate.url || undefined,
      });
    }

    for (const sec of sections) {
      const n = normVer(sec.version);
      if (incVer && !incomingUpdate?.simulated && n === normVer(incVer)) {
        continue;
      }
      out.push({
        ...sec,
        key: `hist:${sec.version}`,
        isCurrent: Boolean(curNorm && n === curNorm),
      });
    }
    return out;
  }, [sections, currentVersion, incomingUpdate, t]);

  useEffect(() => {
    if (!open || !versions.length) return;
    if (!selectedKey || !versions.some((v) => v.key === selectedKey)) {
      setSelectedKey(versions[0].key);
    }
  }, [open, versions, selectedKey]);

  const activeEntry = versions.find((v) => v.key === selectedKey) ?? versions[0] ?? null;

  return (
    <Dialog open={open} onOpenChange={(_e, d) => !d.open && onClose()}>
      <DialogSurface className="studio-changelog-dialog">
        <DialogBody className="studio-changelog-body">
          <DialogTitle
            action={
              <Button
                appearance="subtle"
                size="small"
                icon={<CloseIcon size={14} />}
                onClick={onClose}
                aria-label={t('common.close', '关闭')}
              />
            }
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span>{t('deps.changelogTitle', '版本更新日志')}</span>
              {currentVersion ? (
                <StatusPill tone="neutral">v{currentVersion}</StatusPill>
              ) : null}
            </div>
          </DialogTitle>

          <DialogContent className="studio-changelog-content">
            {loading && !versions.length ? (
              <div className="studio-changelog-empty">
                <Spinner size="small" />
                <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                  {t('common.loading', '加载中…')}
                </Text>
              </div>
            ) : error ? (
              <div className="studio-changelog-empty">
                <Text size={200} style={{ color: 'var(--studio-danger-fg)' }}>
                  {error}
                </Text>
              </div>
            ) : !versions.length ? (
              <div className="studio-changelog-empty">
                <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                  {t('deps.changelogEmpty', '未找到本地更新日志。')}
                </Text>
              </div>
            ) : (
              <div className="studio-changelog-split">
                <aside
                  className="studio-changelog-rail"
                  aria-label={t('deps.changelogVersions', '历史版本')}
                >
                  {versions.map((item) => {
                    const active = item.key === activeEntry?.key;
                    return (
                      <button
                        key={item.key}
                        type="button"
                        className="studio-changelog-ver-btn"
                        data-active={active ? '1' : undefined}
                        onClick={() => setSelectedKey(item.key)}
                      >
                        <div className="studio-changelog-ver-top">
                          <strong>v{item.version}</strong>
                          {item.isIncoming ? (
                            <span className="studio-changelog-tag studio-changelog-tag-new">
                              {item.isSimulated
                                ? t('deps.simulatedShort', '模拟')
                                : t('deps.changelogLatest', '新版本')}
                            </span>
                          ) : item.isCurrent ? (
                            <span className="studio-changelog-tag studio-changelog-tag-cur">
                              {t('deps.changelogCurrent', '当前')}
                            </span>
                          ) : null}
                        </div>
                        {item.date ? <span className="studio-changelog-ver-date">{item.date}</span> : null}
                      </button>
                    );
                  })}
                </aside>

                <section className="studio-changelog-reader">
                  {activeEntry ? (
                    <>
                      <div className="studio-changelog-reader-head">
                        <div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <strong style={{ fontSize: 16 }}>
                              Endfield Studio v{activeEntry.version}
                            </strong>
                            {activeEntry.isIncoming ? (
                              <StatusPill tone="info">
                                {activeEntry.isSimulated
                                  ? t('deps.simulatedBadge', '模拟演练')
                                  : t('deps.changelogAvailable', '可更新')}
                              </StatusPill>
                            ) : activeEntry.isCurrent ? (
                              <StatusPill tone="success">
                                {t('deps.changelogCurrentBadge', '当前安装版本')}
                              </StatusPill>
                            ) : null}
                          </div>
                          {activeEntry.date ? (
                            <div style={{ fontSize: 11.5, color: 'var(--studio-text-muted)', marginTop: 2 }}>
                              {activeEntry.date}
                            </div>
                          ) : null}
                        </div>
                        {activeEntry.releaseUrl ? (
                          <Button
                            size="small"
                            appearance="subtle"
                            icon={<ExternalLinkIcon size={13} />}
                            onClick={() => window.open(activeEntry.releaseUrl, '_blank', 'noopener')}
                          >
                            GitHub Release
                          </Button>
                        ) : null}
                      </div>
                      <div className="studio-changelog-reader-scroll">
                        <MarkdownView markdown={activeEntry.body} />
                      </div>
                    </>
                  ) : null}
                </section>
              </div>
            )}
          </DialogContent>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}
