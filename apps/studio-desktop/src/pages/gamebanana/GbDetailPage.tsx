/**
 * GameBanana mod detail — desktop-style locked-viewport workspace:
 * compact header bar, independent left content pane (gallery + tabbed
 * overview/updates/comments), and a pinned right action rail.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useParams, useSearch } from '@tanstack/react-router';
import { Button, makeStyles, Spinner, Text } from '@fluentui/react-components';
import { ExternalLinkIcon } from '../../components/Icons';
import { PageContainer, StatusPill } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type {
  GbDetailRecord,
  GbPostRecord,
  GbUpdateRecord,
} from '../../rpc/schema';
import { GbAvatar } from './GbAvatar';
import { GbDetailGallery } from './GbDetailGallery';
import { GbDetailRail } from './GbFilesRail';
import { sanitizeGbHtml } from './gbHtml';
import { GbPostsTab, GbUpdatesTab } from './GbPostThread';

const useStyles = makeStyles({
  header: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    flexWrap: 'wrap',
    flexShrink: 0,
  },
  title: {
    fontSize: '15px',
    fontWeight: 700,
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    maxWidth: '40%',
  },
  split: {
    display: 'flex',
    gap: '14px',
    flex: 1,
    minHeight: 0,
    overflow: 'hidden',
  },
  mainCol: {
    flex: 1,
    minWidth: 0,
    minHeight: 0,
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  tabBar: {
    display: 'flex',
    gap: '2px',
    borderBottom: '1px solid var(--studio-border)',
    flexShrink: 0,
  },
  tabBtn: {
    padding: '7px 13px',
    fontSize: '12.5px',
    fontWeight: 600,
    color: 'var(--studio-text-muted)',
    background: 'none',
    border: 'none',
    borderBottom: '2px solid transparent',
    cursor: 'pointer',
    display: 'inline-flex',
    alignItems: 'center',
    gap: '6px',
  },
  tabBtnActive: {
    color: 'var(--studio-text)',
    borderBottom: '2px solid var(--studio-gold)',
  },
  tabCount: {
    fontSize: '10.5px',
    padding: '1px 6px',
    borderRadius: '999px',
    backgroundColor: 'var(--studio-card-subtle)',
    border: '1px solid var(--studio-border)',
  },
  tabViewport: {
    flex: 1,
    minHeight: 0,
    overflowY: 'auto',
    paddingRight: '4px',
  },
  contentCard: {
    maxWidth: '880px',
    margin: '0 auto',
    backgroundColor: 'var(--studio-card-bg)',
    border: '1px solid var(--studio-border)',
    borderRadius: '10px',
    padding: '14px 16px',
  },
});

type TabKey = 'overview' | 'updates' | 'posts';

export function GbDetailPage() {
  const styles = useStyles();
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { modId } = useParams({ from: '/gamebanana/$modId' });
  const search = useSearch({ strict: false }) as { model?: string };
  const model = search.model || 'Mod';

  const [detail, setDetail] = useState<GbDetailRecord | null>(null);
  const [error, setError] = useState('');
  const [tab, setTab] = useState<TabKey>('overview');
  const [shotIndex, setShotIndex] = useState(0);
  const [lightbox, setLightbox] = useState(false);
  const [revealed, setRevealed] = useState(false);

  const [posts, setPosts] = useState<GbPostRecord[] | null>(null);
  const [postsTotal, setPostsTotal] = useState(0);
  const [postsPage, setPostsPage] = useState(1);
  const [postsLoading, setPostsLoading] = useState(false);
  const [updates, setUpdates] = useState<GbUpdateRecord[] | null>(null);

  const nsfwMode = useMemo(() => {
    try {
      const saved = window.localStorage.getItem('gb.nsfwMode');
      if (saved === 'blur' || saved === 'show') {
        return saved;
      }
    } catch {
      // Ignore storage errors.
    }
    return 'hide';
  }, []);
  const gated = Boolean(detail?.nsfw) && nsfwMode !== 'show' && !revealed;

  useEffect(() => {
    let cancelled = false;
    setDetail(null);
    setError('');
    setPosts(null);
    setUpdates(null);
    setShotIndex(0);
    setRevealed(false);
    call('gb.detail', { id: Number(modId), model })
      .then((res) => {
        if (cancelled) {
          return;
        }
        setDetail(res);
        setTab('overview');
      })
      .catch((err) => {
        if (!cancelled) {
          setError(String(err).slice(0, 200));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [modId, model]);

  const loadPosts = useCallback(
    (page: number, append: boolean) => {
      if (!detail) {
        return;
      }
      setPostsLoading(true);
      call('gb.posts', {
        id: detail.id,
        model: detail.model || 'Mod',
        page,
      })
        .then((res) => {
          setPosts((prev) => (append && prev ? [...prev, ...res.posts] : res.posts));
          setPostsTotal(res.totalRecords);
          setPostsPage(page);
        })
        .catch(() => setPosts((prev) => prev ?? []))
        .finally(() => setPostsLoading(false));
    },
    [detail],
  );

  useEffect(() => {
    if (tab === 'posts' && posts === null && detail) {
      loadPosts(1, false);
    }
    if (tab === 'updates' && updates === null && detail) {
      call('gb.updates', { id: detail.id, model: detail.model || 'Mod', page: 1 })
        .then((res) => setUpdates(res.updates))
        .catch(() => setUpdates([]));
    }
  }, [tab, posts, updates, detail, loadPosts]);

  const sanitizedOverviewHtml = useMemo(
    () => (detail?.textHtml ? sanitizeGbHtml(detail.textHtml) : ''),
    [detail?.textHtml],
  );

  if (error) {
    return (
      <PageContainer>
        <div className={styles.header}>
          <Button appearance="subtle" onClick={() => void navigate({ to: '/gamebanana' })}>
            ← {t('gb.detail.back', '返回模组站')}
          </Button>
        </div>
        <Text style={{ color: 'var(--pill-err-fg)' }}>{error}</Text>
      </PageContainer>
    );
  }

  if (!detail) {
    return (
      <PageContainer>
        <div style={{ padding: 80, textAlign: 'center' }}>
          <Spinner />
        </div>
      </PageContainer>
    );
  }

  const shots = detail.screenshots ?? [];
  const tabs: Array<{ key: TabKey; label: string; count?: number }> = [
    { key: 'overview', label: t('gb.detail.tabOverview', '介绍') },
    {
      key: 'updates',
      label: t('gb.detail.tabUpdates', '更新日志'),
      count: detail.updatesCount ?? 0,
    },
    {
      key: 'posts',
      label: t('gb.detail.tabPosts', '评论'),
      count: detail.postCount ?? 0,
    },
  ];

  return (
    <PageContainer fullHeight>
      <div className={styles.header}>
        <Button
          appearance="subtle"
          size="small"
          onClick={() => void navigate({ to: '/gamebanana' })}
        >
          ← {t('gb.detail.back', '返回模组站')}
        </Button>
        <span className={styles.title} title={detail.name}>
          {detail.name}
        </span>
        {detail.subCategory ? <StatusPill tone="info">{detail.subCategory}</StatusPill> : null}
        {detail.version ? <StatusPill tone="accent">v{detail.version}</StatusPill> : null}
        {detail.nsfw ? <StatusPill tone="error">18+</StatusPill> : null}
        {detail.obsolete ? (
          <StatusPill tone="warning">{t('gb.detail.obsolete', '已过时')}</StatusPill>
        ) : null}
        <div style={{ flex: 1 }} />
        <Text size={200} style={{ color: 'var(--studio-text-muted)', whiteSpace: 'nowrap' }}>
          ♥ {detail.likes ?? 0} · ↓ {detail.downloads ?? 0} · 👁 {detail.views ?? 0}
        </Text>
        {detail.profileUrl ? (
          <Button
            size="small"
            icon={<ExternalLinkIcon size={13} />}
            onClick={() =>
              window.open(detail.profileUrl, '_blank', 'noopener,noreferrer')
            }
          >
            GameBanana
          </Button>
        ) : null}
      </div>

      <div className={styles.split}>
        <div className={styles.mainCol}>
          <GbDetailGallery
            shots={shots}
            shotIndex={shotIndex}
            onSelectShot={setShotIndex}
            gated={gated}
            onReveal={() => setRevealed(true)}
            lightboxOpen={lightbox}
            onChangeLightbox={setLightbox}
          />

          <div className={styles.tabBar}>
            {tabs.map(({ key, label, count }) => (
              <button
                key={key}
                type="button"
                className={`${styles.tabBtn} ${tab === key ? styles.tabBtnActive : ''}`}
                onClick={() => setTab(key)}
              >
                {label}
                {count != null && count > 0 ? (
                  <span className={styles.tabCount}>{count}</span>
                ) : null}
              </button>
            ))}
          </div>

          <div className={styles.tabViewport}>
            {tab === 'overview' ? (
              <div className={styles.contentCard}>
                {detail.description ? (
                  <Text
                    size={200}
                    style={{ display: 'block', marginBottom: 8, fontWeight: 600 }}
                  >
                    {detail.description}
                  </Text>
                ) : null}
                {sanitizedOverviewHtml ? (
                  <div
                    className="gb-rich-text"
                    dangerouslySetInnerHTML={{
                      __html: sanitizedOverviewHtml,
                    }}
                  />
                ) : (
                  <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                    {t('gb.detail.noOverview', '作者没有填写介绍。')}
                  </Text>
                )}
                {detail.credits.length > 0 ? (
                  <div style={{ marginTop: 12 }}>
                    <Text
                      size={200}
                      weight="semibold"
                      style={{ display: 'block', marginBottom: 6 }}
                    >
                      {t('gb.detail.credits', '贡献者')}
                    </Text>
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                      {detail.credits.map((c) => (
                        <span
                          key={`${c.group}-${c.name}`}
                          title={c.group}
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: 6,
                            padding: '2px 9px 2px 2px',
                            borderRadius: 999,
                            border: '1px solid var(--studio-border)',
                            backgroundColor: 'var(--studio-card-bg)',
                            fontSize: 12,
                            fontWeight: 600,
                          }}
                        >
                          <GbAvatar url={c.avatarUrl} name={c.name} size={18} />
                          {c.name}
                        </span>
                      ))}
                    </div>
                  </div>
                ) : null}
              </div>
            ) : null}

            {tab === 'updates' ? <GbUpdatesTab updates={updates} /> : null}

            {tab === 'posts' ? (
              <GbPostsTab
                posts={posts}
                postsTotal={postsTotal}
                postsLoading={postsLoading}
                onLoadMore={() => loadPosts(postsPage + 1, true)}
              />
            ) : null}
          </div>
        </div>

        <GbDetailRail detail={detail} />
      </div>
    </PageContainer>
  );
}
