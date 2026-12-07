/** Global background-job center anchored in the title bar. */
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { Button, ProgressBar, Text } from '@fluentui/react-components';
import { call } from '../rpc/client';
import { useJobStore, type JobEntry } from '../stores/jobStore';
import { StatusPill, type PillTone } from './StudioPrimitives';
import { CloseIcon, JobCenterIcon, LogsIcon, StopIcon, TrashIcon } from './Icons';

const STATUS_TONES: Record<string, PillTone> = {
  running: 'accent',
  done: 'success',
  error: 'error',
  cancelled: 'warning',
};

function jobTitle(job: JobEntry, texoptLabel: string): string {
  if (job.kind === 'texopt' || job.progress?.stage === 'texopt') {
    return texoptLabel;
  }
  return job.label || job.kind || job.jobId;
}

export function BackgroundJobsButton({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const jobs = useJobStore((s) => s.jobs);
  const jobOrder = useJobStore((s) => s.order);
  const removeJobs = useJobStore((s) => s.removeJobs);

  const orderedJobs = useMemo(() => {
    return jobOrder
      .map((id) => jobs[id])
      .filter((job): job is JobEntry => Boolean(job))
      .sort((a, b) => (a.status === 'running' ? 0 : 1) - (b.status === 'running' ? 0 : 1));
  }, [jobs, jobOrder]);
  const runningCount = orderedJobs.filter((job) => job.status === 'running').length;
  const finishedJobs = orderedJobs.filter((job) => job.status !== 'running');
  const visibleJobs = orderedJobs.slice(0, 8);

  const clearFinished = async () => {
    try {
      await call('job.clearFinished');
      removeJobs(finishedJobs.map((job) => job.jobId));
    } catch {
      // Keep the rows when the backend cannot clear them.
    }
  };

  return (
    <>
      <button
        type="button"
        className="studio-jobcenter-btn"
        data-active={runningCount > 0 ? '1' : undefined}
        title={t('jobs.center', '任务')}
        aria-label={t('jobs.center', '任务')}
        aria-expanded={open}
        onClick={() => onOpenChange(!open)}
      >
        <JobCenterIcon size={14} />
        {runningCount > 0 ? <span className="studio-jobcenter-count">{runningCount}</span> : null}
      </button>

      {open ? (
        <>
          <div className="studio-popover-backdrop" onClick={() => onOpenChange(false)} />
          <div className="studio-jobs-popover" role="dialog" aria-label={t('jobs.center', '任务')}>
            <div className="studio-jobs-header">
              <strong>{t('jobs.center', '任务')}</strong>
              {runningCount > 0 ? (
                <StatusPill tone="accent">{t('jobs.running', '运行中')} {runningCount}</StatusPill>
              ) : null}
              <div style={{ flex: 1 }} />
              {finishedJobs.length > 0 ? (
                <Button
                  size="small"
                  appearance="subtle"
                  icon={<TrashIcon size={12} />}
                  title={t('jobs.clearFinished', '清理完成')}
                  onClick={() => void clearFinished()}
                />
              ) : null}
              <Button
                size="small"
                appearance="subtle"
                icon={<LogsIcon size={12} />}
                title={t('jobs.openLogs', '打开任务日志')}
                onClick={() => {
                  onOpenChange(false);
                  void navigate({ to: '/logs' });
                }}
              />
              <Button
                size="small"
                appearance="subtle"
                icon={<CloseIcon size={12} />}
                title={t('common.close', '关闭')}
                onClick={() => onOpenChange(false)}
              />
            </div>

            {visibleJobs.length === 0 ? (
              <div className="studio-jobs-empty">{t('jobs.empty', '暂无后台任务')}</div>
            ) : (
              <div className="studio-jobs-list">
                {visibleJobs.map((job) => {
                  const pct = typeof job.progress?.percent === 'number' ? job.progress.percent : undefined;
                  const stepName = typeof job.progress?.name === 'string' ? job.progress.name : '';
                  return (
                    <div key={job.jobId} className="studio-job-row">
                      <div className="studio-job-row-top">
                        <strong title={job.jobId}>{jobTitle(job, t('queue.texoptJob', '贴图优化'))}</strong>
                        <StatusPill tone={STATUS_TONES[job.status] ?? 'neutral'}>
                          {t(`jobs.${job.status}`, job.status)}
                        </StatusPill>
                        {job.status === 'running' ? (
                          <Button
                            size="small"
                            appearance="subtle"
                            icon={<StopIcon size={12} />}
                            title={t('jobs.cancel', '取消任务')}
                            onClick={() => void call('job.cancel', { jobId: job.jobId }).catch(() => undefined)}
                          />
                        ) : null}
                      </div>
                      {job.status === 'running' ? (
                        <ProgressBar value={pct != null ? pct / 100 : undefined} />
                      ) : null}
                      {stepName || job.error ? (
                        <Text
                          size={100}
                          className={job.error ? 'studio-job-error' : 'studio-job-step'}
                          title={job.error || stepName}
                        >
                          {job.error || stepName}
                          {!job.error && pct != null ? ` (${Math.round(pct)}%)` : ''}
                        </Text>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </>
      ) : null}
    </>
  );
}
