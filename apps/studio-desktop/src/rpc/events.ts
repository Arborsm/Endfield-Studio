/**
 * Bind backend notifications to stores. Called once at startup.
 * Also performs the initial handshake: app.info + settings.get + fs.roots,
 * since the startup fs.roots notification may fire before the webview
 * attaches its listener.
 */
import { applyLanguage, toBackendLanguage } from '../i18n';
import { useAppStore, type FsRoot } from '../stores/appStore';
import { initDownloadStore } from '../stores/downloadStore';
import { useJobStore } from '../stores/jobStore';
import { call, onAnyNotification } from './client';

let booted = false;

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object';
}

export async function bootstrapRpc(): Promise<void> {
  if (booted) {
    return;
  }
  booted = true;
  const app = useAppStore.getState;
  const jobs = useJobStore.getState;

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
          jobs().upsertJob({ jobId: p.jobId, status: 'running', progress: p });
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
          const status =
            p.status === 'done' || p.status === 'error' || p.status === 'cancelled'
              ? p.status
              : 'done';
          jobs().upsertJob({
            jobId: p.jobId,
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
    }
  });

  try {
    const [info, settings, roots] = await Promise.all([
      call('app.info'),
      call('settings.get'),
      call('fs.roots'),
    ]);
    app().setInfo(info);
    app().setSettings(settings.settings);
    app().setWallpaperRef(settings.wallpaperRef ?? null);
    app().setRoots(roots.roots);
    const lang =
      typeof settings.settings.language === 'string'
        ? settings.settings.language
        : undefined;
    applyLanguage(lang);
    const backendLang = toBackendLanguage(lang);
    await call('app.setLanguage', { language: backendLang }).catch(
      () => undefined,
    );
    app().setBackendState('ready');
    initDownloadStore();
    // Prefetch character/weapon roster once into global store so Library & Workspace paint avatars immediately.
    void call('chars.list')
      .then((res) => {
        if (res && Array.isArray(res.characters)) {
          app().setCatalogChars(res.characters, backendLang);
        }
      })
      .catch(() => undefined);
    // Silent startup update check (15-min disk cache; non-blocking)
    void call('app.checkUpdates', { force: false })
      .then((report) => {
        if (report && Array.isArray(report.modules)) {
          app().setUpdateReport(report);
        }
      })
      .catch(() => undefined);
  } catch (error) {
    console.error('backend bootstrap failed', error);
    app().setBackendState('degraded');
  }
}
