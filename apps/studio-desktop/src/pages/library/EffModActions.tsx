/** EFF-specific toolbar actions, inline folder/archive import strip, and stale-export badge. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input } from '@fluentui/react-components';
import { ActivityIcon, FolderIcon, PlusIcon } from '../../components/Icons';
import { StudioCard } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { LibraryTextureDiagnosticsResult } from '../../rpc/schema';
import { useJobStore } from '../../stores/jobStore';
import type { LibraryItem } from './libraryTypes';
import { TextureDiagnosticsWorkbench } from './TextureDiagnosticsWorkbench';

export function ExportStaleBadge({ item }: { item: LibraryItem }) {
  const { t } = useTranslation();
  const severity =
    typeof item.meta.export_severity === 'string' ? item.meta.export_severity : '';
  if (!severity) {
    return null;
  }
  // Keep main cards clean: only surface a converter upgrade badge when a local
  // EFMI source (or retained archive) is ready for one-click reconversion.
  if (severity === 'upgrade' && !item.canReconvert) {
    return null;
  }
  const staleReason =
    typeof item.meta.export_stale_reason === 'string' ? item.meta.export_stale_reason : '';
  const exportedAt =
    typeof item.meta.exported_at === 'string' ? item.meta.exported_at : '';
  const critical = severity === 'critical';
  const isUpgrade = severity === 'upgrade';
  return (
    <span
      title={`${staleReason}${exportedAt ? ` · ${exportedAt}` : ''}`}
      className="lib-cover-pill"
      style={{
        background: critical
          ? 'rgba(185, 28, 28, 0.92)'
          : isUpgrade
            ? 'rgba(14, 116, 144, 0.92)'
            : 'rgba(180, 83, 9, 0.92)',
        color: '#FFF7ED',
      }}
    >
      {critical
        ? t('library.exportStaleCritical', '需重建')
        : isUpgrade
          ? t('library.exportUpgradeReady', '可升级')
          : t('library.exportStaleInfo', '建议重建')}
    </span>
  );
}

export function EffHeaderActions({
  busy,
  scanLoaded,
  onLibraryChanged,
  inCapsule = false,
}: {
  busy: boolean;
  scanLoaded: boolean;
  onLibraryChanged?: () => void;
  inCapsule?: boolean;
}) {
  const { t } = useTranslation();
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false);
  const [diagnosticsData, setDiagnosticsData] = useState<LibraryTextureDiagnosticsResult | null>(null);
  const jobs = useJobStore((s) => s.jobs);
  const seenFinishedTexoptRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    if (!scanLoaded || diagnosticsData) {
      return undefined;
    }
    let cancelled = false;
    call('library.textureDiagnostics', {})
      .then((res) => {
        if (!cancelled) setDiagnosticsData(res);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [scanLoaded, diagnosticsData]);

  // Refresh diagnostics summary automatically whenever a background texopt job finishes.
  useEffect(() => {
    const finishedTexopt = Object.values(jobs).filter(
      (j) =>
        (j.kind === 'texopt' || j.progress?.stage === 'texopt') &&
        (j.status === 'done' || j.status === 'error' || j.status === 'cancelled'),
    );
    let hasNew = false;
    for (const j of finishedTexopt) {
      if (!seenFinishedTexoptRef.current.has(j.jobId)) {
        seenFinishedTexoptRef.current.add(j.jobId);
        hasNew = true;
      }
    }
    if (!hasNew || !scanLoaded || diagnosticsOpen) return;
    call('library.textureDiagnostics', { force: true })
      .then((res) => setDiagnosticsData(res))
      .catch(() => undefined);
  }, [jobs, scanLoaded, diagnosticsOpen]);

  const entryStatus = useMemo(() => {
    if (!diagnosticsData) {
      return {
        risk: 'loading' as const,
        metric: '',
      };
    }
    const activeRows = diagnosticsData.entries.filter((row) => row.active);
    const activeGb = (diagnosticsData.summary.activeVramMb ?? 0) / 1024;
    const totalGb = 7.0 + activeGb;
    const capGb = 12;
    const has8k = activeRows.some((row) => row.count8k > 0);
    const risk =
      totalGb >= capGb * 0.95 || has8k
        ? ('high' as const)
        : totalGb >= capGb * 0.85
          ? ('warn' as const)
          : ('ok' as const);
    return {
      risk,
      metric: activeGb >= 1 ? `${activeGb.toFixed(1)} GB` : `${Math.round(activeGb * 1024)} MB`,
    };
  }, [diagnosticsData]);

  const tooltipText = entryStatus.metric
    ? `${t('library.texdiag.entry', '显存优化')} · ${entryStatus.metric}`
    : t('library.texdiag.entry', '显存优化');

  return (
    <>
      {inCapsule ? (
        <button
          type="button"
          className="lib-cap-btn"
          data-risk={entryStatus.risk}
          disabled={busy}
          title={tooltipText}
          aria-label={tooltipText}
          onClick={() => setDiagnosticsOpen(true)}
        >
          <ActivityIcon size={14} />
          {entryStatus.risk !== 'loading' ? (
            <span className={`lib-cap-dot is-${entryStatus.risk}`} aria-hidden="true" />
          ) : null}
        </button>
      ) : (
        <button
          type="button"
          className="lib-head-btn lib-texdiag-entry"
          data-risk={entryStatus.risk}
          disabled={busy}
          title={tooltipText}
          onClick={() => setDiagnosticsOpen(true)}
        >
          <ActivityIcon size={13} />
          <span>{t('library.texdiag.entry', '显存优化')}</span>
          {entryStatus.metric ? (
            <span className="lib-texdiag-metric">
              <span className={`lib-head-dot is-${entryStatus.risk}`} aria-hidden="true" />
              {entryStatus.metric}
            </span>
          ) : null}
        </button>
      )}
      <TextureDiagnosticsWorkbench
        open={diagnosticsOpen}
        onClose={() => setDiagnosticsOpen(false)}
        onLibraryChanged={onLibraryChanged}
        initialData={diagnosticsData}
        onData={setDiagnosticsData}
      />
    </>
  );
}

export function EffImportCard({
  ecosystem = 'eff',
  busy,
  setBusy,
  onImported,
  onError,
}: {
  ecosystem?: 'eff' | 'efmi';
  busy: boolean;
  setBusy: (busy: boolean) => void;
  onImported: () => void;
  onError: (text: string) => void;
}) {
  const { t } = useTranslation();
  const [importPath, setImportPath] = useState('');

  const runImport = async () => {
    const trimmed = importPath.trim().replace(/^"|"$/g, '');
    if (!trimmed) {
      return;
    }
    setBusy(true);
    try {
      if (ecosystem === 'efmi') {
        await call('ecosystem.mods.import', { ecosystem: 'efmi', sourcePath: trimmed });
      } else {
        await call('library.import', { sourcePath: trimmed });
      }
      setImportPath('');
      onImported();
    } catch (err) {
      onError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const pickImportFolder = async () => {
    const res = await call('app.pickDirectory', {
      title: t('library.import', '导入'),
    }).catch(() => ({ path: '' }));
    if (res.path) {
      setImportPath(res.path);
    }
  };

  const pickImportArchive = async () => {
    const res = await call('app.pickFile', {
      title: t('library.import', '导入'),
      filter: 'Mod archives (*.zip;*.7z;*.rar)|*.zip;*.7z;*.rar|All files (*.*)|*.*',
    }).catch(() => ({ path: '' }));
    if (res.path) {
      setImportPath(res.path);
    }
  };

  return (
    <StudioCard padding="10px 12px" style={{ marginBottom: 10, flexShrink: 0 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <Input
          size="small"
          placeholder={t('library.importPath', '.zip/.7z 压缩包或模组目录路径')}
          value={importPath}
          onChange={(e) => setImportPath(e.target.value)}
          style={{ flex: 1, minWidth: 260 }}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              void runImport();
            }
          }}
        />
        <Button
          size="small"
          icon={<FolderIcon size={13} />}
          onClick={() => void pickImportFolder()}
        >
          {t('workspace.browseFolder', '选择目录')}
        </Button>
        <Button
          size="small"
          icon={<PlusIcon size={13} />}
          onClick={() => void pickImportArchive()}
        >
          {t('workspace.browseArchive', '选择压缩包')}
        </Button>
        <Button
          size="small"
          appearance="primary"
          disabled={busy || !importPath.trim()}
          onClick={() => void runImport()}
        >
          {t('library.importRun', '执行导入')}
        </Button>
      </div>
    </StudioCard>
  );
}
