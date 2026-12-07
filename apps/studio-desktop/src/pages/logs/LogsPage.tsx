/**
 * Logs page: PySide6 LogPage parity with search filter, issues-only toggle,
 * copy, diagnostic archive export, and syntax colors.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Checkbox, Input, makeStyles, Text } from '@fluentui/react-components';
import {
  CopyIcon,
  DownloadIcon,
  SaveIcon,
  SearchIcon,
  TrashIcon,
} from '../../components/Icons';
import {
  PageContainer,
  PageHeader,
  StudioCard,
  StudioSelect,
} from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import { useJobStore } from '../../stores/jobStore';

const useStyles = makeStyles({
  toolbar: {
    display: 'flex',
    gap: '8px',
    alignItems: 'center',
    marginBottom: '12px',
    flexWrap: 'wrap',
    flexShrink: 0,
  },
  streamCard: {
    flex: 1,
    minHeight: 0,
    display: 'flex',
    flexDirection: 'column',
  },
  stream: {
    flex: 1,
    minHeight: 0,
    overflow: 'auto',
    fontFamily: 'Consolas, "Cascadia Mono", monospace',
    fontSize: '12px',
    lineHeight: 1.55,
    whiteSpace: 'pre-wrap',
    wordBreak: 'break-all',
  },
  line: { minHeight: '18px', padding: '1px 4px', borderRadius: '4px' },
});

function classifyLine(line: string): { fg?: string; bg?: string; bold?: boolean } {
  const up = line.toUpperCase();
  if (
    up.includes('[ERROR]') ||
    up.includes('TRACEBACK') ||
    up.includes('EXCEPTION') ||
    up.includes('EXIT CODE')
  ) {
    return { fg: '#F87171', bold: true };
  }
  if (up.includes('[WARN') || /\b\w*WARNING:/i.test(line)) {
    return { fg: '#FBBF24', bg: 'rgba(245, 158, 11, 0.12)', bold: true };
  }
  if (
    line.startsWith('INSTALLED ') ||
    line.startsWith('DONE ') ||
    line.startsWith('READY ')
  ) {
    return { fg: '#4ADE80', bold: true };
  }
  if (
    line.startsWith('[deps]') ||
    line.startsWith('[source]') ||
    line.startsWith('[character]') ||
    line.startsWith('[profile]')
  ) {
    return { fg: '#FBBF24' };
  }
  if (line.startsWith('+ ') || line.startsWith('$ ')) {
    return { fg: '#60A5FA' };
  }
  return {};
}

function clockTimestamp(ts: number): string {
  const d = new Date(ts);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function exportTimestamp(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
}

export function LogsPage() {
  const styles = useStyles();
  const { t } = useTranslation();
  const logs = useJobStore((s) => s.logs);
  const jobs = useJobStore((s) => s.jobs);
  const clearLogs = useJobStore((s) => s.clearLogs);
  const [filter, setFilter] = useState<string>('all');
  const [search, setSearch] = useState('');
  const [onlyIssues, setOnlyIssues] = useState(false);
  const [autoscroll, setAutoscroll] = useState(true);
  const [copied, setCopied] = useState(false);
  const [exporting, setExporting] = useState<'log' | 'zip' | null>(null);
  const [notice, setNotice] = useState<{ tone: 'ok' | 'warn'; text: string } | null>(null);
  const streamRef = useRef<HTMLDivElement>(null);

  const visible = useMemo(() => {
    const q = search.trim().toLowerCase();
    return logs.filter((entry) => {
      if (filter !== 'all' && entry.jobId !== filter) {
        return false;
      }
      if (onlyIssues) {
        const c = classifyLine(entry.line);
        if (!c.bold || (c.fg !== '#F87171' && c.fg !== '#FBBF24')) {
          return false;
        }
      }
      if (q && !entry.line.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [logs, filter, onlyIssues, search]);

  useEffect(() => {
    if (autoscroll && streamRef.current) {
      streamRef.current.scrollTop = streamRef.current.scrollHeight;
    }
  }, [visible.length, autoscroll]);

  const jobIds = [...new Set(logs.map((entry) => entry.jobId))];

  const copyAll = async () => {
    const text = visible
      .map((e) => `[${clockTimestamp(e.at)}] [${e.jobId}] ${e.line}`)
      .join('\n');
    await navigator.clipboard?.writeText(text).catch(() => undefined);
    setCopied(true);
    setTimeout(() => setCopied(false), 1600);
  };

  const fullConsoleText = () =>
    logs
      .map((entry) => `[${clockTimestamp(entry.at)}] [${entry.jobId}] ${entry.line}`)
      .join('\n') +
    (logs.length ? '\n' : '');

  const exportFile = async (kind: 'log' | 'zip') => {
    if (exporting) {
      return;
    }
    setExporting(kind);
    setNotice(null);
    try {
      const ts = exportTimestamp();
      const isLog = kind === 'log';
      const picked = await call('app.pickSaveFile', {
        title: isLog ? t('logs.pickExportLogTitle') : t('logs.pickExportDiagnosticTitle'),
        filter: isLog
          ? 'Log Files (*.log;*.txt)|*.log;*.txt|All files (*.*)|*.*'
          : 'ZIP Archive (*.zip)|*.zip|All files (*.*)|*.*',
        defaultFileName: isLog ? `eff-studio-${ts}.log` : `eff-studio-diag-${ts}.zip`,
      });
      if (!picked.path) {
        return;
      }
      const method = isLog ? 'logs.export' : 'logs.exportDiagnostic';
      const result = await call(method, {
        destination: picked.path,
        consoleText: fullConsoleText(),
      });
      setNotice({
        tone: 'ok',
        text: isLog
          ? t('logs.exportedLog', { path: result.path })
          : t('logs.exportedDiagnostic', {
              path: result.path,
              count: result.fileCount ?? 0,
            }),
      });
    } catch (error) {
      setNotice({
        tone: 'warn',
        text: t('logs.exportFailed', {
          error: error instanceof Error ? error.message : String(error),
        }),
      });
    } finally {
      setExporting(null);
    }
  };

  return (
    <PageContainer fullHeight>
      <PageHeader
        title={t('logs.title')}
        actions={
          <>
            <Button
              size="small"
              icon={<SaveIcon size={14} />}
              disabled={exporting !== null}
              onClick={() => void exportFile('log')}
            >
              {exporting === 'log' ? t('logs.exporting') : t('logs.exportLog')}
            </Button>
            <Button
              size="small"
              appearance="primary"
              icon={<DownloadIcon size={14} />}
              disabled={exporting !== null}
              onClick={() => void exportFile('zip')}
            >
              {exporting === 'zip' ? t('logs.exporting') : t('logs.exportDiagnostic')}
            </Button>
            <Button size="small" icon={<CopyIcon size={14} />} onClick={() => void copyAll()}>
              {copied ? t('logs.copied', '已复制') : t('logs.copy', '复制')}
            </Button>
            <Button size="small" icon={<TrashIcon size={14} />} onClick={clearLogs}>
              {t('logs.clear')}
            </Button>
          </>
        }
      />

      <div className={styles.toolbar}>
        <Input
          size="small"
          contentBefore={<SearchIcon size={13} />}
          placeholder={t('logs.search', '过滤关键字…')}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          style={{ flex: 1, minWidth: 200 }}
        />
        <Button
          size="small"
          appearance={onlyIssues ? 'primary' : 'secondary'}
          onClick={() => setOnlyIssues((v) => !v)}
        >
          {t('logs.onlyIssues', '仅看警告/错误')}
        </Button>
        <StudioSelect
          size="small"
          style={{ width: 175 }}
          value={filter}
          onChange={(val) => setFilter(val)}
          options={[
            { value: 'all', label: t('logs.all') },
            ...jobIds.map((jobId) => ({
              value: jobId,
              label: jobs[jobId]?.label ? `${jobs[jobId].label} (${jobId})` : jobId,
            })),
          ]}
        />
        <Checkbox
          label={t('logs.autoscroll')}
          checked={autoscroll}
          onChange={(_ev, data) => setAutoscroll(data.checked === true)}
        />
      </div>

      {notice ? (
        <StudioCard
          tone={notice.tone}
          padding="7px 10px"
          style={{ marginBottom: 10, flexShrink: 0 }}
        >
          <Text size={200}>{notice.text}</Text>
        </StudioCard>
      ) : null}

      <StudioCard padding="10px 12px" className={styles.streamCard}>
        <div className={styles.stream} ref={streamRef}>
          {visible.length === 0 ? (
            <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
              {t('logs.empty')}
            </Text>
          ) : (
            visible.map((entry, index) => {
              const c = classifyLine(entry.line);
              return (
                <div
                  key={index}
                  className={styles.line}
                  style={{
                    color: c.fg,
                    backgroundColor: c.bg,
                    fontWeight: c.bold ? 600 : undefined,
                  }}
                >
                  <span style={{ opacity: 0.42 }}>[{clockTimestamp(entry.at)}]</span>{' '}
                  <span style={{ opacity: 0.48 }}>[{entry.jobId}]</span> {entry.line}
                </div>
              );
            })
          )}
        </div>
      </StudioCard>
    </PageContainer>
  );
}
