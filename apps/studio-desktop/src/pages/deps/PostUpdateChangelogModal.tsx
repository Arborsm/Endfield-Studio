/**
 * Fixed-height Post-Update Changelog Dialog:
 * Automatically appears after upgrading Endfield Studio to display every
 * release between the previously recorded version and the newly installed one.
 * Also triggerable manually via Shift+click on Settings -> Changelog for testing.
 */
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Text,
} from '@fluentui/react-components';
import { CloseIcon, HistoryIcon, SparklesIcon } from '../../components/Icons';
import { MarkdownView } from '../../components/MarkdownView';
import { StatusPill } from '../../components/StudioPrimitives';
import { normalizeVersion, type PostUpdatePrompt } from './postUpdateChangelog';

export function PostUpdateChangelogModal({
  prompt,
  onClose,
  onViewFullHistory,
}: {
  prompt: PostUpdatePrompt | null;
  onClose: () => void;
  onViewFullHistory?: () => void;
}) {
  const { t } = useTranslation();
  const [activeVersion, setActiveVersion] = useState('');
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const cardRefs = useRef<Record<string, HTMLElement | null>>({});

  const open = Boolean(prompt && prompt.sections.length > 0);
  const sections = prompt?.sections ?? [];
  const curNorm = normalizeVersion(prompt?.currentVersion || '');
  const prevNorm = normalizeVersion(prompt?.previousVersion || '');
  const showJumpBar = sections.length > 1;

  useEffect(() => {
    if (!open || !sections.length) {
      return;
    }
    setActiveVersion(sections[0].version);
    if (scrollRef.current) {
      scrollRef.current.scrollTop = 0;
    }
  }, [open, prompt?.currentVersion, prompt?.previousVersion, sections.length]);

  const jumpToVersion = (ver: string) => {
    setActiveVersion(ver);
    const el = cardRefs.current[ver];
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  };

  return (
    <Dialog open={open} onOpenChange={(_e, d) => !d.open && onClose()}>
      <DialogSurface className="studio-postupdate-dialog">
        <DialogBody className="studio-postupdate-body">
          <div className="studio-postupdate-head">
            <DialogTitle className="studio-postupdate-title">
              <div className="studio-postupdate-title-row">
                <span className="studio-postupdate-icon">
                  <SparklesIcon size={16} />
                </span>
                <span>
                  {t('deps.postUpdateTitle', '已更新至 v{{version}}', {
                    version: curNorm || prompt?.currentVersion || '',
                  })}
                </span>
                {prevNorm && prevNorm !== curNorm ? (
                  <StatusPill tone="info">
                    v{prevNorm} → v{curNorm}
                  </StatusPill>
                ) : null}
                {sections.length > 1 ? (
                  <StatusPill tone="neutral">
                    {t('deps.postUpdateVersionCount', '共 {{count}} 个版本', {
                      count: sections.length,
                    })}
                  </StatusPill>
                ) : null}
                {prompt?.isPreview ? (
                  <span className="studio-exp-badge">
                    {t('deps.postUpdatePreviewBadge', '测试预览')}
                  </span>
                ) : null}
              </div>
            </DialogTitle>
            <Button
              appearance="subtle"
              size="small"
              icon={<CloseIcon size={14} />}
              onClick={onClose}
              aria-label={t('common.close', '关闭')}
            />
          </div>

          <DialogContent className="studio-postupdate-content">
            {showJumpBar ? (
              <nav
                className="studio-postupdate-jumps"
                aria-label={t('deps.postUpdateJumpVersions', '本次更新包含的版本')}
              >
                {sections.map((sec) => {
                  const isActive = sec.version === activeVersion;
                  return (
                    <button
                      key={sec.version}
                      type="button"
                      className="studio-postupdate-jump-btn"
                      data-active={isActive ? '1' : undefined}
                      onClick={() => jumpToVersion(sec.version)}
                    >
                      <span>v{normalizeVersion(sec.version)}</span>
                      {sec.date ? (
                        <span className="studio-postupdate-jump-date">{sec.date}</span>
                      ) : null}
                    </button>
                  );
                })}
              </nav>
            ) : null}

            <div ref={scrollRef} className="studio-postupdate-scroll">
              {sections.map((sec) => {
                const verNorm = normalizeVersion(sec.version);
                const isCurrent = Boolean(curNorm && verNorm === curNorm);
                return (
                  <article
                    key={sec.version}
                    ref={(node) => {
                      cardRefs.current[sec.version] = node;
                    }}
                    className="studio-postupdate-version-card"
                  >
                    <header className="studio-postupdate-version-head">
                      <div className="studio-postupdate-version-title">
                        <strong>Endfield Studio v{verNorm}</strong>
                        {isCurrent ? (
                          <StatusPill tone="success">
                            {t('deps.changelogCurrentBadge', '当前安装版本')}
                          </StatusPill>
                        ) : null}
                      </div>
                      {sec.date ? (
                        <Text size={200} className="studio-postupdate-version-date">
                          {sec.date}
                        </Text>
                      ) : null}
                    </header>
                    <div className="studio-postupdate-version-body">
                      <MarkdownView markdown={sec.body} />
                    </div>
                  </article>
                );
              })}
            </div>

            <footer className="studio-postupdate-footer">
              <div>
                {onViewFullHistory ? (
                  <Button
                    size="small"
                    appearance="subtle"
                    icon={<HistoryIcon size={13} />}
                    onClick={onViewFullHistory}
                  >
                    {t('deps.viewFullChangelog', '查看全部历史版本日志')}
                  </Button>
                ) : null}
              </div>
              <Button size="medium" appearance="primary" onClick={onClose}>
                {t('deps.postUpdateAck', '我知道了')}
              </Button>
            </footer>
          </DialogContent>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}
