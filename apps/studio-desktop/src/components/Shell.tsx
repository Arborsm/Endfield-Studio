/** Application shell: Wallpaper/Scrim layers, optional tri-strip, minimal frameless TitleBar, global drag-drop, routed outlet. */
import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useRouterState } from '@tanstack/react-router';
import { getCurrentWebviewWindow } from '@tauri-apps/api/webviewWindow';
import { Button, makeStyles, Spinner, Text, tokens } from '@fluentui/react-components';
import { ecosystemFromPath } from '../ecosystems/registry';
import type { EcosystemStatusSnapshot } from '../ecosystems/types';
import {
  dropDuplicateSummary,
  dropUnknownSummary,
  type DropUnknownEntry,
} from '../files/dropFeedback';
import { studioFileUrl } from '../files/studioFileUrl';
import { call, onNotification } from '../rpc/client';

const ChangelogModal = lazy(() =>
  import('../pages/deps/ChangelogModal').then((m) => ({ default: m.ChangelogModal })),
);
const PostUpdateChangelogModal = lazy(() =>
  import('../pages/deps/PostUpdateChangelogModal').then((m) => ({
    default: m.PostUpdateChangelogModal,
  })),
);
import { isEcosystemEnabled, useAppStore } from '../stores/appStore';
import { formatBytes } from '../stores/downloadStore';
import { isDarkMode, readAppearance, WALLPAPER_PRESETS } from '../theme';
import { CloseIcon } from './Icons';
import { StudioCard } from './StudioPrimitives';
import { TitleBar } from './TitleBar';

const useStyles = makeStyles({
  frame: {
    display: 'flex',
    flexDirection: 'column',
    height: '100vh',
    overflow: 'hidden',
    backgroundColor: 'var(--studio-bg)',
    color: 'var(--studio-text)',
    position: 'relative',
    zIndex: 1,
  },
  body: {
    display: 'flex',
    flex: 1,
    minHeight: 0,
    overflow: 'hidden',
    position: 'relative',
    zIndex: 1,
  },
  content: {
    display: 'flex',
    flexDirection: 'column',
    flex: 1,
    minHeight: 0,
    overflow: 'auto',
    padding: '16px 22px',
    backgroundColor: 'var(--studio-bg)',
    minWidth: 0,
  },
  fullBleedContent: {
    display: 'flex',
    flexDirection: 'column',
    flex: 1,
    minHeight: 0,
    overflow: 'hidden',
    padding: 0,
    position: 'relative',
    minWidth: 0,
  },
  dropOverlay: {
    position: 'fixed',
    inset: '50px 0 0 0',
    zIndex: 90,
    backgroundColor: 'rgba(15, 23, 42, 0.52)',
    backdropFilter: 'blur(6px)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    pointerEvents: 'none',
  },
  dropBox: {
    padding: '28px 40px',
    borderRadius: '14px',
    border: '2px dashed var(--studio-gold)',
    backgroundColor: 'var(--studio-card-bg)',
    boxShadow: '0 16px 48px rgba(0,0,0,0.35)',
    textAlign: 'center',
    maxWidth: '460px',
  },
  toastWrap: {
    position: 'fixed',
    top: '58px',
    right: '18px',
    zIndex: 95,
    maxWidth: '420px',
  },
  progressWrap: {
    position: 'fixed',
    top: '58px',
    right: '18px',
    zIndex: 96,
    width: '340px',
  },
  progressBar: {
    height: '4px',
    borderRadius: '2px',
    backgroundColor: 'var(--studio-border)',
    overflow: 'hidden',
    position: 'relative',
  },
  progressFill: {
    height: '100%',
    borderRadius: '2px',
    backgroundColor: tokens.colorBrandBackground,
    transitionProperty: 'width',
    transitionDuration: '0.2s',
  },
  progressSlide: {
    position: 'absolute',
    top: 0,
    bottom: 0,
    width: '40%',
    borderRadius: '2px',
    backgroundColor: tokens.colorBrandBackground,
    animationName: {
      from: { left: '-40%' },
      to: { left: '100%' },
    },
    animationDuration: '1.1s',
    animationIterationCount: 'infinite',
    animationTimingFunction: 'ease-in-out',
  },
});

const DROP_PROGRESS_TERMINAL_HIDE_MS = 900;

export function Shell({ children }: { children: ReactNode }) {
  const styles = useStyles();
  const { t } = useTranslation();
  const navigate = useNavigate();
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const settings = useAppStore((s) => s.settings);
  const wallpaperRef = useAppStore((s) => s.wallpaperRef);
  const backendState = useAppStore((s) => s.backendState);
  const activeEcosystem = useAppStore((s) => s.activeEcosystem);
  const setActiveEcosystem = useAppStore((s) => s.setActiveEcosystem);
  const setEcosystemStatus = useAppStore((s) => s.setEcosystemStatus);
  const viewerFullscreen = useAppStore((s) => s.viewerFullscreen);
  const setViewerTarget = useAppStore((s) => s.setViewerTarget);
  const setPendingWorkspaceMod = useAppStore((s) => s.setPendingWorkspaceMod);
  const setPendingBemMod = useAppStore((s) => s.setPendingBemMod);
  const dropToast = useAppStore((s) => s.dropToast);
  const setDropToast = useAppStore((s) => s.setDropToast);
  const dropProgress = useAppStore((s) => s.dropProgress);
  const setDropProgress = useAppStore((s) => s.setDropProgress);
  const updateReport = useAppStore((s) => s.updateReport);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const postUpdatePrompt = useAppStore((s) => s.postUpdatePrompt);
  const setPostUpdatePrompt = useAppStore((s) => s.setPostUpdatePrompt);

  const [dragOver, setDragOver] = useState(false);
  const [fullChangelogOpen, setFullChangelogOpen] = useState(false);
  const pathnameRef = useRef(pathname);
  pathnameRef.current = pathname;
  const activeEcosystemRef = useRef(activeEcosystem);
  activeEcosystemRef.current = activeEcosystem;
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const tRef = useRef(t);
  tRef.current = t;

  const appearance = useMemo(() => readAppearance(settings), [settings]);
  const dark = isDarkMode(appearance.mode);
  const wallpaperBackground = useMemo(() => {
    if (appearance.wallpaperId === 'custom' && wallpaperRef) {
      return `url("${studioFileUrl(wallpaperRef.rootId, wallpaperRef.relativePath)}")`;
    }
    const preset = WALLPAPER_PRESETS.find((w) => w.id === appearance.wallpaperId);
    if (!preset) {
      return '';
    }
    return dark ? preset.dark : preset.light;
  }, [appearance.wallpaperId, dark, wallpaperRef]);

  useEffect(() => {
    const owner = ecosystemFromPath(pathname);
    if (owner && owner !== activeEcosystem) {
      setActiveEcosystem(owner);
    }
  }, [pathname, activeEcosystem, setActiveEcosystem]);

  useEffect(() => {
    if (backendState !== 'ready') {
      return;
    }
    call('ecosystem.status')
      .then((snap) => setEcosystemStatus(snap))
      .catch(() => undefined);
  }, [backendState, setEcosystemStatus]);

  useEffect(() => {
    return onNotification('ecosystem.status.changed', (params) => {
      if (params && typeof params === 'object' && 'ecosystems' in params) {
        setEcosystemStatus(params as EcosystemStatusSnapshot);
      }
    });
  }, [setEcosystemStatus]);

  useEffect(() => {
    return onNotification('drop.progress', (params) => {
      const p =
        params && typeof params === 'object'
          ? (params as {
              phase?: string;
              name?: string;
              index?: number;
              total?: number;
              bytesDone?: number;
              bytesTotal?: number;
            })
          : {};
      setDropProgress({
        phase: p.phase || 'scan',
        name: p.name || '',
        index: p.index ?? 0,
        total: p.total ?? 0,
        bytesDone: p.bytesDone ?? 0,
        bytesTotal: p.bytesTotal ?? 0,
      });
    });
  }, [setDropProgress]);

  useEffect(() => {
    if (!dropToast) {
      return;
    }
    const timer = window.setTimeout(() => setDropToast(null), 5000);
    return () => window.clearTimeout(timer);
  }, [dropToast, setDropToast]);

  useEffect(() => {
    if (!dropProgress || (dropProgress.phase !== 'done' && dropProgress.phase !== 'error')) {
      return;
    }
    const timer = window.setTimeout(() => setDropProgress(null), DROP_PROGRESS_TERMINAL_HIDE_MS);
    return () => window.clearTimeout(timer);
  }, [dropProgress, setDropProgress]);

  useEffect(() => {
    if (typeof window === 'undefined' || !('__TAURI_INTERNALS__' in window)) {
      return;
    }
    let disposed = false;
    let unlisten: (() => void) | undefined;
    try {
      getCurrentWebviewWindow()
        .onDragDropEvent((event) => {
          if (disposed) return;
          const kind = event.payload.type;
          if (kind === 'enter' || kind === 'over') {
            setDragOver(true);
          } else if (kind === 'leave') {
            setDragOver(false);
          } else if (kind === 'drop') {
            setDragOver(false);
            const paths = event.payload.paths ?? [];
            if (!paths.length) {
              return;
            }
            void (async () => {
              const route = pathnameRef.current;
              if (route === '/textures') {
                window.dispatchEvent(new CustomEvent('textures-drop', { detail: paths }));
                return;
              }
              const tr = tRef.current;
              const rawInstallDir = settingsRef.current.install_dir;
              const installDir =
                typeof rawInstallDir === 'string' && rawInstallDir ? rawInstallDir : undefined;
              try {
                if (route !== '/viewer') {
                  setDropProgress({
                    phase: 'start',
                    name: paths.length === 1 ? paths[0].replace(/.*[\\/]/, '') : '',
                    index: 0,
                    total: paths.length,
                    bytesDone: 0,
                    bytesTotal: 0,
                  });
                }
                if (route === '/viewer') {
                  setViewerTarget({ path: paths[0] });
                  setDropToast({
                    tone: 'info',
                    message: tr('shell.dropViewer', '已载入预览包：{{name}}', {
                      name: paths[0].replace(/.*[\\/]/, ''),
                    }),
                    ts: Date.now(),
                  });
                  return;
                }
                if (route === '/queue' || route === '/eco/bem/queue') {
                  const targetEco = route === '/eco/bem/queue' ? 'bem' : 'eff';
                  const res = await call('queue.ingest', {
                    paths,
                    installDir,
                    targetEcosystem: targetEco,
                  });
                  let importedEff = 0;
                  if (res.effPaths?.length) {
                    const dropRes = await call('library.drop', { paths: res.effPaths });
                    importedEff = dropRes.outcomes.reduce(
                      (acc, o) => acc + (o.kind === 'eff' ? (o.imported?.length ?? 0) : 0),
                      0,
                    );
                  }
                  const parts: string[] = [];
                  if (res.added?.length) {
                    parts.push(
                      tr('library.dropStaged', '已将 {{count}} 个 EFMI 模组加入转换队列', {
                        count: res.added.length,
                      }),
                    );
                  }
                  if (importedEff) {
                    parts.push(
                      tr('library.dropImported', '已导入 {{count}} 个 EFF 包', {
                        count: importedEff,
                      }),
                    );
                  }
                  if (res.duplicates?.length) {
                    parts.push(dropDuplicateSummary(tr, res.duplicates));
                  }
                  if (res.unknown?.length) {
                    parts.push(dropUnknownSummary(tr, res.unknown));
                  }
                  setDropToast({
                    tone:
                      parts.length && !res.unknown?.length
                        ? 'success'
                        : res.added?.length || importedEff
                          ? 'info'
                          : 'warning',
                    message: parts.join(' · ') || tr('library.dropUnknown', '拖入的内容无法识别'),
                    ts: Date.now(),
                  });
                  return;
                }
                if (route === '/workspace') {
                  const res = await call('efmi.preparePaths', { paths });
                  if (res.effPaths?.length) {
                    const dropRes = await call('library.drop', { paths: res.effPaths });
                    const imp = dropRes.outcomes.reduce(
                      (acc, o) => acc + (o.kind === 'eff' ? (o.imported?.length ?? 0) : 0),
                      0,
                    );
                    if (imp) {
                      setDropToast({
                        tone: 'success',
                        message: tr('library.dropImported', '已导入 {{count}} 个 EFF 包', {
                          count: imp,
                        }),
                        ts: Date.now(),
                      });
                    }
                  }
                  if (res.items.length === 1) {
                    setPendingWorkspaceMod(res.items[0].path);
                    setDropToast({
                      tone: 'success',
                      message: tr('shell.dropWorkspaceOne', '已载入 EFMI 模组：{{name}}', {
                        name: res.items[0].name,
                      }),
                      ts: Date.now(),
                    });
                  } else if (res.items.length > 1) {
                    await call('queue.add', {
                      items: res.items.map((it) => ({
                        modDir: it.path,
                        name: it.name,
                        character: it.character || undefined,
                        detectedCharacter: it.character || undefined,
                        detectionReason: it.reason || undefined,
                        installDir,
                        enabled: true,
                      })),
                    });
                    setDropToast({
                      tone: 'info',
                      message: tr('library.dropStaged', '已将 {{count}} 个 EFMI 模组加入转换队列', {
                        count: res.items.length,
                      }),
                      ts: Date.now(),
                    });
                    void navigate({ to: '/queue' });
                  } else if (!res.effPaths?.length) {
                    setDropToast({
                      tone: 'warning',
                      message: res.unknown?.length
                        ? dropUnknownSummary(tr, res.unknown)
                        : tr('library.dropUnknown', '拖入的内容无法识别'),
                      ts: Date.now(),
                    });
                  }
                  return;
                }

                // Default: ecosystem-aware routing across EFMI / EFF / BEM
                const rawEco = activeEcosystemRef.current;
                const eco = isEcosystemEnabled(settingsRef.current, rawEco) ? rawEco : 'eff';
                const dropRes = await call('ecosystem.drop', { paths, ecosystem: eco });
                let importedEff = 0;
                let importedBem = 0;
                let importedEfmi = 0;
                const stagedDirs: string[] = [];
                const failures: DropUnknownEntry[] = [];
                for (const o of dropRes.outcomes ?? []) {
                  if (o.kind === 'eff') {
                    importedEff += o.imported?.length ?? 0;
                  } else if (o.kind === 'bem' || o.kind === 'bem_bundle') {
                    importedBem += o.imported?.length ?? 0;
                  } else if (o.kind === 'efmi_imported') {
                    importedEfmi += o.imported?.length ?? 0;
                  } else if (o.kind === 'efmi') {
                    stagedDirs.push(...(o.staged ?? []));
                  } else if (o.kind === 'error' || o.kind === 'missing' || o.kind === 'unknown') {
                    failures.push({
                      path: o.path,
                      name: o.path.replace(/.*[\\/]/, ''),
                      reason: o.error || o.reason || o.kind,
                    });
                  }
                }
                const parts: string[] = [];
                if (importedEff) {
                  parts.push(
                    tr('library.dropImported', '已导入 {{count}} 个 EFF 包', {
                      count: importedEff,
                    }),
                  );
                }
                if (importedBem) {
                  parts.push(
                    tr('library.dropImportedBem', '已导入 {{count}} 个 BEM 包', {
                      count: importedBem,
                    }),
                  );
                }
                if (importedEfmi) {
                  parts.push(
                    tr('library.dropImportedEfmi', '已部署 {{count}} 个 EFMI 模组', {
                      count: importedEfmi,
                    }),
                  );
                }
                if (stagedDirs.length >= 1) {
                  await call('queue.ingest', {
                    paths: stagedDirs,
                    installDir,
                    targetEcosystem: eco === 'bem' ? 'bem' : 'eff',
                  });
                  parts.push(
                    tr('library.dropStaged', '已将 {{count}} 个 EFMI 模组加入转换队列', {
                      count: stagedDirs.length,
                    }),
                  );
                  if (!importedEff && !importedBem) {
                    void navigate({ to: eco === 'bem' ? '/eco/bem/queue' : '/queue' });
                  }
                }
                if (failures.length) {
                  parts.push(dropUnknownSummary(tr, failures));
                }
                setDropToast({
                  tone:
                    importedEff || importedBem || importedEfmi || stagedDirs.length
                      ? 'success'
                      : 'warning',
                  message: parts.join(' · ') || tr('library.dropUnknown', '拖入的内容无法识别'),
                  ts: Date.now(),
                });
              } catch (err) {
                setDropToast({
                  tone: 'error',
                  message: String(err),
                  ts: Date.now(),
                });
              } finally {
                setDropProgress(null);
              }
            })();
          }
        })
        .then((fn) => {
          if (disposed) fn();
          else unlisten = fn;
        })
        .catch(() => undefined);
    } catch {
      // Non-Tauri web preview.
    }
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, [navigate, setDropProgress, setDropToast, setPendingBemMod, setPendingWorkspaceMod, setViewerTarget]);

  const studioUpdate = useMemo(
    () => (updateReport?.modules ?? []).find((m) => m.key === 'studio') ?? null,
    [updateReport],
  );

  const dismissPostUpdatePrompt = (openFullHistory = false) => {
    const active = postUpdatePrompt;
    setPostUpdatePrompt(null);
    if (active && !active.isPreview && active.currentVersion) {
      updateSettings({ changelog_seen_version: active.currentVersion });
      void call('settings.set', {
        patch: { changelog_seen_version: active.currentVersion },
      }).catch(() => undefined);
    }
    if (openFullHistory) {
      setFullChangelogOpen(true);
    }
  };

  const isViewer = pathname === '/viewer';
  const isWorkshop = pathname === '/workshop';
  const isQueue = pathname === '/queue' || pathname === '/eco/bem/queue';
  const hideChrome = isViewer && viewerFullscreen;

  const dropPhaseLabel = (phase: string): string => {
    const key = `shell.dropPhase${phase.charAt(0).toUpperCase() + phase.slice(1)}`;
    return t(key, phase);
  };
  const dropBytesText = dropProgress
    ? dropProgress.bytesTotal > 0
      ? `${formatBytes(dropProgress.bytesDone)} / ${formatBytes(dropProgress.bytesTotal)}`
      : dropProgress.bytesDone > 0
        ? formatBytes(dropProgress.bytesDone)
        : ''
    : '';
  const dropPct =
    dropProgress && dropProgress.bytesTotal > 0
      ? Math.min(100, Math.round((dropProgress.bytesDone / dropProgress.bytesTotal) * 100))
      : 0;

  return (
    <>
      <div
        className="studio-wallpaper-layer"
        style={{ backgroundImage: wallpaperBackground || undefined }}
      />
      <div className="studio-wallpaper-scrim" />

      <div className={`studio-shell-frame ${styles.frame}`}>
        {!hideChrome ? (
          <>
            <div className="studio-tri-strip">
              <i />
              <i />
              <i />
            </div>
            <TitleBar />
          </>
        ) : null}

        <div className={styles.body}>
          <main
            className={
              isViewer || isWorkshop || isQueue
                ? `studio-shell-main ${styles.fullBleedContent}`
                : `studio-shell-main ${styles.content}`
            }
          >
            {children}
          </main>
        </div>

        {dragOver ? (
          <div className={styles.dropOverlay}>
            <div className={styles.dropBox}>
              <Text size={500} weight="semibold" block>
                {t('shell.dropHintTitle', '松开以导入或加入转换队列')}
              </Text>
              <Text size={200} style={{ color: 'var(--studio-text-muted)', marginTop: 6 }} block>
                {t(
                  'shell.dropHintDesc',
                  '支持 EFF 模组包、EFMI 模组目录或压缩包（.zip / .7z / .rar）',
                )}
              </Text>
            </div>
          </div>
        ) : null}

        {dropProgress ? (
          <div className={styles.progressWrap}>
            <StudioCard padding="11px 14px">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                <Spinner size="tiny" />
                <Text size={200} weight="semibold" style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {dropPhaseLabel(dropProgress.phase)}
                  {dropProgress.name ? ` · ${dropProgress.name}` : ''}
                </Text>
                {dropBytesText ? (
                  <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                    {dropBytesText}
                  </Text>
                ) : null}
              </div>
              <div className={styles.progressBar}>
                {dropPct > 0 ? (
                  <div className={styles.progressFill} style={{ width: `${dropPct}%` }} />
                ) : (
                  <div className={styles.progressSlide} />
                )}
              </div>
            </StudioCard>
          </div>
        ) : null}

        {dropToast ? (
          <div className={styles.toastWrap}>
            <StudioCard
              tone={
                dropToast.tone === 'error'
                  ? 'warn'
                  : dropToast.tone === 'success'
                    ? 'ok'
                    : dropToast.tone === 'warning'
                      ? 'warn'
                      : 'info'
              }
              padding="10px 12px"
            >
              <div style={{ display: 'flex', alignItems: 'flex-start', gap: 10 }}>
                <Text
                  size={200}
                  style={{
                    flex: 1,
                    minWidth: 0,
                    overflowWrap: 'anywhere',
                    wordBreak: 'break-word',
                    maxHeight: 140,
                    overflowY: 'auto',
                  }}
                >
                  {dropToast.message}
                </Text>
                <Button
                  appearance="subtle"
                  size="small"
                  icon={<CloseIcon size={12} />}
                  onClick={() => setDropToast(null)}
                />
              </div>
            </StudioCard>
          </div>
        ) : null}
        {postUpdatePrompt ? (
          <Suspense fallback={null}>
            <PostUpdateChangelogModal
              prompt={postUpdatePrompt}
              onClose={() => dismissPostUpdatePrompt(false)}
              onViewFullHistory={() => dismissPostUpdatePrompt(true)}
            />
          </Suspense>
        ) : null}

        {fullChangelogOpen ? (
          <Suspense fallback={null}>
            <ChangelogModal
              open={fullChangelogOpen}
              onClose={() => setFullChangelogOpen(false)}
              incomingUpdate={studioUpdate}
            />
          </Suspense>
        ) : null}
      </div>
    </>
  );
}
