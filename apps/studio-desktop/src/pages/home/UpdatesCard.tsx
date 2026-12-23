/** Updates card: version table matching PySide6 HomePage parity. */
import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import {
  Button,
  makeStyles,
  Spinner,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  Text,
} from '@fluentui/react-components';
import { ExternalLinkIcon, RefreshIcon } from '../../components/Icons';
import { StatusPill, StudioCard } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { UpdateCheckReport } from '../../rpc/schema';
import { isUpdateModuleRelevant, useAppStore } from '../../stores/appStore';

const useStyles = makeStyles({
  header: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    marginBottom: '10px',
  },
  tableWrap: {
    maxHeight: '290px',
    overflow: 'auto',
    border: '1px solid var(--studio-border)',
    borderRadius: '8px',
    backgroundColor: 'var(--studio-card-subtle)',
  },
});

export function UpdatesCard() {
  const styles = useStyles();
  const { t } = useTranslation();
  const navigate = useNavigate();
  const backendState = useAppStore((s) => s.backendState);
  const settings = useAppStore((s) => s.settings);
  const [report, setReport] = useState<UpdateCheckReport | null>(null);
  const [checking, setChecking] = useState(false);
  const [failed, setFailed] = useState('');

  const check = useCallback((force: boolean) => {
    setChecking(true);
    setFailed('');
    call('app.checkUpdates', { force })
      .then((result) => setReport(result))
      .catch((err) => setFailed(String(err)))
      .finally(() => setChecking(false));
  }, []);

  useEffect(() => {
    if (backendState !== 'ready') {
      return;
    }
    check(false);
  }, [backendState, check]);

  const modules = (report?.modules ?? []).filter((m) => isUpdateModuleRelevant(m.key, settings));
  const updates = modules.filter((m) => m.has_update);

  return (
    <StudioCard padding="14px 16px" style={{ display: 'flex', flexDirection: 'column' }}>
      <div className={styles.header}>
        <Text size={400} weight="semibold">
          {t('home.updates', '版本雷达')}
        </Text>
        {report?.checked_at ? (
          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
            {report.checked_at}
          </Text>
        ) : null}
        {updates.length > 0 ? (
          <StatusPill tone="info">
            {t('home.updatesAvailable', '{{count}} 个可用更新', { count: updates.length })}
          </StatusPill>
        ) : null}
        <div style={{ flex: 1 }} />
        <Button
          size="small"
          icon={checking ? <Spinner size="extra-small" /> : <RefreshIcon size={14} />}
          disabled={checking}
          onClick={() => check(true)}
          title={t('home.checkUpdates', 'Check now')}
        >
          {t('home.checkUpdates', 'Check now')}
        </Button>
      </div>

      {modules.length > 0 ? (
        <div className={styles.tableWrap}>
          <Table size="small">
            <TableHeader>
              <TableRow>
                <TableHeaderCell style={{ width: '27%' }}>
                  {t('home.colModule', '模块')}
                </TableHeaderCell>
                <TableHeaderCell style={{ width: '25%' }}>
                  {t('home.colVersion', '版本')}
                </TableHeaderCell>
                <TableHeaderCell>{t('home.colStatus', '状态')}</TableHeaderCell>
                <TableHeaderCell style={{ width: 76 }}>
                  {t('home.colAction', '操作')}
                </TableHeaderCell>
              </TableRow>
            </TableHeader>
            <TableBody>
              {modules.map((m) => {
                const shortName = m.name.split('（')[0].split('(')[0].trim();
                const verText =
                  m.has_update && m.remote_version && m.remote_version !== m.local_version
                    ? `${m.local_version || '-'} → ${m.remote_version}`
                    : m.local_version || '-';
                return (
                  <TableRow key={m.key}>
                    <TableCell title={m.name}>
                      <Text size={200} weight="medium">
                        {shortName}
                      </Text>
                    </TableCell>
                    <TableCell title={verText}>
                      <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                        {verText}
                      </Text>
                    </TableCell>
                    <TableCell style={{ overflow: 'hidden' }}>
                      <StatusPill
                        tone={m.has_update ? 'info' : m.error ? 'warning' : 'success'}
                        title={m.status_text}
                        style={{ maxWidth: '100%' }}
                      >
                        <span
                          style={{
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                        >
                          {m.status_text}
                        </span>
                      </StatusPill>
                    </TableCell>
                    <TableCell>
                      {m.has_update && m.can_in_app_update ? (
                        <Button
                          size="small"
                          appearance="primary"
                          onClick={() => void navigate({ to: '/deps' })}
                        >
                          {t('home.updateBtn', '更新')}
                        </Button>
                      ) : m.url ? (
                        <Button
                          size="small"
                          appearance="subtle"
                          icon={<ExternalLinkIcon size={13} />}
                          onClick={() => window.open(m.url, '_blank', 'noopener')}
                          title={m.url}
                        />
                      ) : null}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </div>
      ) : (
        <div style={{ padding: '24px 12px', textAlign: 'center' }}>
          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
            {failed
              ? failed.slice(0, 140)
              : checking
                ? t('home.checkingUpdates', 'checking…')
                : t('home.noUpdateData', 'no update data yet')}
          </Text>
        </div>
      )}
    </StudioCard>
  );
}
