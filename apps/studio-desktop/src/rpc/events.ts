/**
 * Bind backend notifications to stores. Called once at startup.
 * Also performs the initial handshake: app.info + settings.get + fs.roots,
 * since the startup fs.roots notification may fire before the webview
 * attaches its listener.
 */
import { applyLanguage, toBackendLanguage } from '../i18n';
import {
  compareVersions,
  normalizeVersion,
  selectUpdatedChangelogSections,
} from '../pages/deps/postUpdateChangelog';
import { useAppStore, type FsRoot } from '../stores/appStore';
import { initDownloadStore } from '../stores/downloadStore';
import { useJobStore, type JobEntry } from '../stores/jobStore';
import { call, onAnyNotification } from './client';

let booted = false;
let charsInFlight: Promise<void> | null = null;
const STARTUP_UPDATE_CHECK_DELAY_MS = 1500;

export function ensureCatalogChars(backendLang: string): Promise<void> {
  const app = useAppStore.getState();
  if (app.catalogChars.length > 0) {
    return Promise.resolve();
  }
  if (charsInFlight) {
    return charsInFlight;
  }
  charsInFlight = call('chars.list')
    .then((res) => {
      if (res && Array.isArray(res.characters)) {
        useAppStore.getState().setCatalogChars(res.characters, backendLang);
      }
    })
    .catch(() => undefined)
    .finally(() => {
      charsInFlight = null;
    });
  return charsInFlight;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object';
}

function normalizeJobStatus(
  status: unknown,
  fallback: JobEntry['status'] = 'running',
): JobEntry['status'] {
  return status === 'done' || status === 'error' || status === 'cancelled' || status === 'running'
    ? status
    : fallback;
}

export async function bootstrapRpc(): Promise<void> {
  if (booted) {
    return;
  }
  booted = true;
  const app = useAppStore.getState;
  const jobs = useJobStore.getState;
  let depsRevision = 0;

  onAnyNotification((method, params) => {
    const p = isRecord(params) ? params : {};
    switch (method) {
      case 'fs.roots': {
        const roots = Array.isArray(p.roots) ? (p.roots as FsRoot[]) : [];
        app().setRoots(roots);
        break;
      }
      case 'settings.changed': {
        const nextSettings = isRecord(p.settings) ? p.settings : {};
        app().setSettings(nextSettings);
        const lang =
          typeof nextSettings.language === 'string' ? nextSettings.language : undefined;
        applyLanguage(lang);
        const backendLang = toBackendLanguage(lang);
        void call('app.setLanguage', { language: backendLang })
          .then(() => call('chars.list', { force: true }))
          .then((res) => {
            if (Array.isArray(res?.characters)) {
              app().setCatalogChars(res.characters, backendLang);
            }
          })
          .catch(() => undefined);
        break;
      }
      case 'job.progress': {
        if (typeof p.jobId === 'string') {
          jobs().upsertJob({
            jobId: p.jobId,
            kind: typeof p.kind === 'string' ? p.kind : undefined,
            label: typeof p.label === 'string' ? p.label : undefined,
            status: 'running',
            progress: p,
          });
        }
        break;
      }
      case 'job.log': {
        if (typeof p.jobId === 'string') {
          const lines = Array.isArray(p.lines)
            ? p.lines.filter((line): line is string => typeof line === 'string')
            : [];
          jobs().appendLogs(p.jobId, lines);
        }
        break;
      }
      case 'job.done': {
        if (typeof p.jobId === 'string') {
          const status = normalizeJobStatus(p.status, 'done');
          // The settings page may be unmounted during installation. Never carry
          // a pre-install update badge into the next visit.
          if (p.kind === 'deps') {
            ++depsRevision;
            app().setUpdateReport(null);
          }
          jobs().upsertJob({
            jobId: p.jobId,
            kind: typeof p.kind === 'string' ? p.kind : undefined,
            label: typeof p.label === 'string' ? p.label : undefined,
            status,
            error: typeof p.error === 'string' ? p.error : undefined,
            artifacts: isRecord(p.artifacts)
              ? (p.artifacts as Record<string, string>)
              : undefined,
            progress: isRecord(p.progress) ? p.progress : undefined,
          });
        }
        break;
      }
      case 'eff.lod.progress': {
        const pkg = typeof p.packageDir === 'string' ? p.packageDir : '';
        if (pkg) {
          const folder = pkg.replace(/\\/g, '/').split('/').filter(Boolean).pop() || pkg;
          const pct = typeof p.percent === 'number' ? p.percent : 0;
          const stage = typeof p.stage === 'string' ? p.stage : '';
          const msg = typeof p.message === 'string' ? p.message : stage;
          jobs().upsertJob({
            jobId: `local-lod:${pkg}`,
            kind: 'lod',
            label: folder,
            status: stage === 'error' ? 'error' : pct >= 100 || stage === 'done' ? 'done' : 'running',
            error: stage === 'error' ? msg : undefined,
            progress: { stage: 'lod', name: msg, percent: pct },
          });
        }
        break;
      }
      case 'eff.optimize.progress': {
        const pkg = typeof p.packageDir === 'string' ? p.packageDir : '';
        if (pkg) {
          const folder = pkg.replace(/\\/g, '/').split('/').filter(Boolean).pop() || pkg;
          const pct = typeof p.percent === 'number' ? p.percent : 0;
          const stage = typeof p.stage === 'string' ? p.stage : '';
          const msg = typeof p.message === 'string' ? p.message : stage;
          jobs().upsertJob({
            jobId: `local-texopt:${pkg}`,
            kind: 'texrepack',
            label: folder,
            status: stage === 'error' ? 'error' : pct >= 100 || stage === 'done' ? 'done' : 'running',
            error: stage === 'error' ? msg : undefined,
            progress: { stage: 'texrepack', name: msg, percent: pct },
          });
        }
        break;
      }
      case 'drop.progress': {
        const rawPath = typeof p.path === 'string' ? p.path : '';
        const name = typeof p.name === 'string' ? p.name : rawPath.split(/[\\/]/).pop() || '';
        const phase = typeof p.phase === 'string' ? p.phase : '';
        if (rawPath || name) {
          const doneBytes = typeof p.bytesDone === 'number' ? p.bytesDone : 0;
          const totalBytes = typeof p.bytesTotal === 'number' ? p.bytesTotal : 0;
          const pct = totalBytes > 0 ? Math.min(100, Math.round((doneBytes / totalBytes) * 100)) : phase === 'done' ? 100 : undefined;
          jobs().upsertJob({
            jobId: `local-drop:${rawPath || name}`,
            kind: 'drop',
            label: name || rawPath,
            status: phase === 'done' ? 'done' : phase === 'error' ? 'error' : 'running',
            progress: { stage: 'drop', name: phase, percent: pct },
          });
        }
        break;
      }
    }
  });

  try {
    const [info, settings] = await Promise.all([
      call('app.info'),
      call('settings.get'),
    ]);
    app().setInfo(info);
    app().setSettings(settings.settings);
    app().setWallpaperRef(settings.wallpaperRef ?? null);
    const infoRoots = (info as { roots?: FsRoot[] }).roots;
    if (Array.isArray(infoRoots)) {
      app().setRoots(infoRoots);
    } else {
      const roots = await call('fs.roots');
      app().setRoots(roots.roots);
    }
    const lang =
      typeof settings.settings.language === 'string'
        ? settings.settings.language
        : undefined;
    applyLanguage(lang);
    const backendLang = toBackendLanguage(lang);
    // Do not block ready state on app.setLanguage; chain chars.list after it.
    const langReady = call('app.setLanguage', { language: backendLang }).catch(
      () => undefined,
    );
    app().setBackendState('ready');
    initDownloadStore();
    void call('job.status')
      .then((res) => {
        for (const summary of res.jobs ?? []) {
          if (jobs().jobs[summary.jobId]) continue; // Live events supersede the startup snapshot.
          jobs().upsertJob({
            jobId: summary.jobId,
            kind: summary.kind,
            label: summary.label,
            status: normalizeJobStatus(summary.status),
            progress: summary.progress,
            error: summary.error,
            artifacts: summary.artifacts,
          });
        }
      })
      .catch(() => undefined);
    // Prefetch character/weapon roster once into global store so Library & Workspace paint avatars immediately.
    void langReady.then(() => ensureCatalogChars(backendLang));
    // Defer silent update check slightly so it does not contend with the initial library.scan.
    const startupRevision = depsRevision;
    window.setTimeout(() => {
      void call('app.checkUpdates', { force: false })
        .then((report) => {
          if (startupRevision === depsRevision && !app().updateReport && Array.isArray(report?.modules)) {
            app().setUpdateReport(report);
          }
        })
        .catch(() => undefined);
    }, STARTUP_UPDATE_CHECK_DELAY_MS);

    // Post-update changelog check & baseline version recording
    const currentVersion = normalizeVersion(info.version || '');
    const seenVersion = normalizeVersion(
      typeof settings.settings.changelog_seen_version === 'string'
        ? settings.settings.changelog_seen_version
        : '',
    );
    if (currentVersion) {
      if (!seenVersion) {
        app().updateSettings({ changelog_seen_version: currentVersion });
        void call('settings.set', {
          patch: { changelog_seen_version: currentVersion },
        }).catch(() => undefined);
      } else if (compareVersions(currentVersion, seenVersion) > 0) {
        void call('app.changelog')
          .then((res) => {
            const updatedSections = selectUpdatedChangelogSections(
              res.sections ?? [],
              seenVersion,
              currentVersion,
            );
            if (updatedSections.length > 0) {
              app().setPostUpdatePrompt({
                previousVersion: seenVersion,
                currentVersion,
                sections: updatedSections,
                isPreview: false,
              });
            } else {
              app().updateSettings({ changelog_seen_version: currentVersion });
              void call('settings.set', {
                patch: { changelog_seen_version: currentVersion },
              }).catch(() => undefined);
            }
          })
          .catch(() => undefined);
      }
    }
  } catch (error) {
    console.error('backend bootstrap failed', error);
    app().setBackendState('degraded');
  }
}
