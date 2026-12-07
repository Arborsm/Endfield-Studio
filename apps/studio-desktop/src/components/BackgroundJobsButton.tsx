/** Global background-activity & download center anchored in the title bar. */
import { useEffect, useMemo, useState } from 'react';
import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { Button, ProgressBar, Spinner, Text } from '@fluentui/react-components';
import { call } from '../rpc/client';
import {
  activeDownloads,
  cancelDownload,
  clearFinishedDownloads,
  completionMessage,
  finishedDownloads,
  formatBytes,
  formatEta,
  formatSpeed,
  redeployDownload,
  removeDownload,
  useDownloadStore,
  type DownloadRecord,
} from '../stores/downloadStore';
import { useJobStore, type JobEntry } from '../stores/jobStore';
import { StatusPill, type PillTone } from './StudioPrimitives';
import {
  CloseIcon,
  DownloadIcon,
  JobCenterIcon,
  LogsIcon,
  StopIcon,
  TrashIcon,
} from './Icons';

type CenterTab = 'all' | 'downloads' | 'tasks';

const JOB_STATUS_TONES: Record<string, PillTone> = {
  running: 'accent',
  done: 'success',
  error: 'error',
  cancelled: 'warning',
};

const DL_STATUS_TONES: Record<string, PillTone> = {
  queued: 'info',
  downloading: 'accent',
  verifying: 'info',
  processing: 'accent',
  done: 'success',
  error: 'error',
  cancelled: 'neutral',
  interrupted: 'warning',
};

function jobTitle(job: JobEntry, t: TFunction<'translation', undefined>): string {
  if (job.kind === 'texopt' || job.progress?.stage === 'texopt') {
    return t('queue.texoptJob', '批量贴图优化');
  }
  if (job.kind === 'lod') {
    return `${t('jobs.kindLod', 'LOD 生成')} · ${job.label}`;
  }
  if (job.kind === 'texrepack') {
    return `${t('jobs.kindTexrepack', '贴图重排')} · ${job.label}`;
  }
  if (job.kind === 'drop') {
    return `${t('jobs.kindDrop', '导入处理')} · ${job.label}`;
  }
  if (job.kind === 'deps') {
    return `${t('jobs.kindDeps', '依赖安装')} · ${job.label}`;
  }
  if (job.kind === 'self-update') {
    return `${t('jobs.kindUpdate', '应用更新')} · ${job.label}`;
  }
  return job.label || job.kind || job.jobId;
}

function downloadStatusLabel(
  rec: DownloadRecord,
  t: TFunction<'translation', undefined>,
): string {
  const keys: Record<string, [string, string]> = {
    queued: ['gb.dl.queued', '排队中'],
    downloading: ['gb.dl.downloading', '下载中'],
    verifying: ['gb.dl.verifying', '校验中'],
    processing: ['gb.dl.processing', '处理中'],
    done: ['gb.dl.done', '已完成'],
    error: ['gb.dl.error', '失败'],
    cancelled: ['gb.dl.cancelled', '已取消'],
    interrupted: ['gb.dl.interrupted', '已中断'],
  };
  const entry = keys[rec.status];
  return entry ? t(entry[0], entry[1]) : rec.status;
}

function DownloadItemRow({ rec, active }: { rec: DownloadRecord; active: boolean }) {
  const { t } = useTranslation();

  if (active) {
    const pct = rec.total ? Math.min(100, Math.round((rec.bytes / rec.total) * 100)) : null;
    const indeterminate =
      rec.status === 'queued' ||
      rec.status === 'verifying' ||
      rec.status === 'processing' ||
      pct === null;
    return (
      <div className="studio-job-row studio-job-row-active">
        <div className="studio-job-row-top">
          <span className="studio-job-kind-icon" aria-hidden="true">
            <DownloadIcon size={12} />
          </span>
          <strong title={rec.file}>{rec.file}</strong>
          <StatusPill tone={DL_STATUS_TONES[rec.status] ?? 'accent'}>
            {downloadStatusLabel(rec, t)}
          </StatusPill>
          <Button
            size="small"
            appearance="subtle"
            icon={<CloseIcon size={11} />}
            title={t('gb.dl.cancel', '取消')}
            onClick={() => void cancelDownload(rec.id)}
          />
        </div>
        {rec.modName ? (
          <div className="studio-job-sub" title={rec.modName}>
            {rec.modName}
          </div>
        ) : null}
        <ProgressBar value={indeterminate ? undefined : (pct ?? 0) / 100} />
        <div className="studio-job-meta-row">
          <span>
            {pct != null ? `${pct}%` : downloadStatusLabel(rec, t)}
            {rec.speed ? ` · ${formatSpeed(rec.speed)}` : ''}
            {formatEta(rec) ? ` · ${formatEta(rec)}` : ''}
          </span>
          <span>
            {formatBytes(rec.bytes)}
            {rec.total ? ` / ${formatBytes(rec.total)}` : ''}
          </span>
        </div>
      </div>
    );
  }

  const msg = completionMessage(rec);
  const outcome = msg?.message || rec.error || '';
  const targetBadge =
    rec.targetEcosystem && rec.targetEcosystem !== 'none'
      ? `→ ${rec.targetEcosystem.toUpperCase()}`
      : '';

  return (
    <div className="studio-job-row">
      <div className="studio-job-row-top">
        <span className="studio-job-kind-icon" aria-hidden="true">
          <DownloadIcon size={12} />
        </span>
        <strong title={rec.file}>{rec.file}</strong>
        {targetBadge ? <StatusPill tone="info">{targetBadge}</StatusPill> : null}
        <StatusPill
          tone={
            rec.deployState === 'failed_fallback_ready'
              ? 'warning'
              : (DL_STATUS_TONES[rec.status] ?? 'neutral')
          }
        >
          {downloadStatusLabel(rec, t)}
        </StatusPill>
        <Button
          size="small"
          appearance="subtle"
          icon={<TrashIcon size={11} />}
          title={t('gb.dl.remove', '移除记录')}
          onClick={() => void removeDownload(rec.id)}
        />
      </div>
      {rec.modName ? (
        <div className="studio-job-sub" title={rec.modName}>
          {rec.modName}
        </div>
      ) : null}
      <div className="studio-job-meta-row">
        <span className={rec.status === 'error' ? 'studio-job-error' : 'studio-job-step'} title={outcome}>
          {outcome || downloadStatusLabel(rec, t)}
        </span>
        <span style={{ flexShrink: 0 }}>{formatBytes(rec.bytes || rec.total || 0)}</span>
      </div>
      {rec.deployState === 'failed_fallback_ready' ? (
        <div className="studio-job-actions">
          {rec.kind === 'efmi' ? (
            <Button
              size="small"
              appearance="secondary"
              onClick={() => void redeployDownload(rec.id, 'efmi')}
            >
              {t('gb.fallbackDeployEfmi', '改部署到 EFMI 原版')}
            </Button>
          ) : null}
          {rec.kind === 'eff' ? (
            <Button
              size="small"
              appearance="secondary"
              onClick={() => void redeployDownload(rec.id, 'eff')}
            >
              {t('gb.deployToEff', '部署到 EFF')}
            </Button>
          ) : null}
          {rec.kind === 'bem' || rec.kind === 'bem_bundle' ? (
            <Button
              size="small"
              appearance="secondary"
              onClick={() => void redeployDownload(rec.id, 'bem')}
            >
              {t('gb.deployToBem', '部署到 BEM')}
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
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
  const dlRecords = useDownloadStore((s) => s.records);
  const dlPanelOpen = useDownloadStore((s) => s.panelOpen);
  const setDlPanelOpen = useDownloadStore((s) => s.setPanelOpen);
  const [tab, setTab] = useState<CenterTab>('all');

  // If legacy callers open the download store drawer, route them to this unified popover.
  useEffect(() => {
    if (dlPanelOpen) {
      setTab('downloads');
      onOpenChange(true);
      setDlPanelOpen(false);
    }
  }, [dlPanelOpen, onOpenChange, setDlPanelOpen]);

  const orderedJobs = useMemo(() => {
    return jobOrder
      .map((id) => jobs[id])
      .filter((job): job is JobEntry => Boolean(job))
      .sort((a, b) => (a.status === 'running' ? 0 : 1) - (b.status === 'running' ? 0 : 1));
  }, [jobs, jobOrder]);

  const activeDl = useMemo(() => activeDownloads(dlRecords), [dlRecords]);
  const finishedDl = useMemo(() => finishedDownloads(dlRecords), [dlRecords]);

  const runningJobsCount = orderedJobs.filter((job) => job.status === 'running').length;
  const finishedJobs = orderedJobs.filter((job) => job.status !== 'running');
  const totalActiveCount = runningJobsCount + activeDl.length;
  const totalDownloadsCount = activeDl.length + finishedDl.length;
  const totalTasksCount = orderedJobs.length;
  const totalFinishedCount = finishedJobs.length + finishedDl.length;

  const showDownloads = tab === 'all' || tab === 'downloads';
  const showTasks = tab === 'all' || tab === 'tasks';
  const visibleJobs = orderedJobs.slice(0, 12);
  const visibleFinishedDl = finishedDl.slice(0, 12);

  const hasClearable =
    (tab === 'downloads' && finishedDl.length > 0) ||
    (tab === 'tasks' && finishedJobs.length > 0) ||
    (tab === 'all' && totalFinishedCount > 0);

  const hasAnythingInTab =
    (showDownloads && totalDownloadsCount > 0) || (showTasks && totalTasksCount > 0);

  const clearFinished = async () => {
    if (showTasks && finishedJobs.length > 0) {
      const backendFinished = finishedJobs.filter((j) => !j.jobId.startsWith('local-'));
      if (backendFinished.length > 0) {
        try {
          await call('job.clearFinished');
        } catch {
          // Local removal still proceeds for synthetic rows.
        }
      }
      removeJobs(finishedJobs.map((job) => job.jobId));
    }
    if (showDownloads && finishedDl.length > 0) {
      await clearFinishedDownloads();
    }
  };

  return (
    <div className="studio-jobcenter-wrap">
      <button
        type="button"
        className="studio-jobcenter-btn"
        data-active={totalActiveCount > 0 ? '1' : undefined}
        data-open={open ? '1' : undefined}
        title={t('jobs.centerTitle', '后台任务与下载')}
        aria-label={t('jobs.centerTitle', '后台任务与下载')}
        aria-expanded={open}
        onClick={() => onOpenChange(!open)}
      >
        {totalActiveCount > 0 ? (
          <Spinner size="extra-tiny" />
        ) : (
          <JobCenterIcon size={14} />
        )}
        <span className="studio-jobcenter-label">
          {totalActiveCount > 0
            ? t('jobs.activeShort', '进行中')
            : t('jobs.center', '任务')}
        </span>
        {totalActiveCount > 0 ? (
          <span className="studio-jobcenter-pill">{totalActiveCount}</span>
        ) : totalDownloadsCount + totalTasksCount > 0 ? (
          <span className="studio-jobcenter-dot" aria-hidden="true" />
        ) : null}
      </button>

      {open ? (
        <>
          <div className="studio-popover-backdrop" onClick={() => onOpenChange(false)} />
          <div
            className="studio-jobs-popover"
            role="dialog"
            aria-label={t('jobs.centerTitle', '后台任务与下载')}
            data-testid="download-center"
          >
            <div className="studio-jobs-header">
              <div className="studio-jobs-title">
                <strong>{t('jobs.centerTitle', '后台任务与下载')}</strong>
                {totalActiveCount > 0 ? (
                  <StatusPill tone="accent">
                    {t('jobs.running', '运行中')} {totalActiveCount}
                  </StatusPill>
                ) : null}
              </div>
              <div className="studio-jobs-head-actions">
                {hasClearable ? (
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
            </div>

            <div className="studio-jobs-tabs" role="tablist">
              {(
                [
                  ['all', t('jobs.tabAll', '全部'), totalDownloadsCount + totalTasksCount],
                  ['downloads', t('jobs.tabDownloads', '下载'), totalDownloadsCount],
                  ['tasks', t('jobs.tabTasks', '任务'), totalTasksCount],
                ] as const
              ).map(([id, label, count]) => (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={tab === id}
                  className={
                    tab === id ? 'studio-jobs-tab studio-jobs-tab-active' : 'studio-jobs-tab'
                  }
                  onClick={() => setTab(id)}
                >
                  <span>{label}</span>
                  {count > 0 ? <span className="studio-jobs-tab-cnt">{count}</span> : null}
                </button>
              ))}
            </div>

            {!hasAnythingInTab ? (
              <div className="studio-jobs-empty">
                <div className="studio-jobs-empty-icon">
                  {tab === 'downloads' ? <DownloadIcon size={17} /> : <JobCenterIcon size={17} />}
                </div>
                <strong>
                  {tab === 'downloads'
                    ? t('gb.dl.empty', '暂无下载')
                    : t('jobs.empty', '暂无任务')}
                </strong>
              </div>
            ) : (
              <div className="studio-jobs-list">
                {showDownloads && activeDl.length > 0 ? (
                  <>
                    <div className="studio-jobs-section-label">
                      {t('gb.dl.activeSection', '下载进行中')} ({activeDl.length})
                    </div>
                    {activeDl.map((rec) => (
                      <DownloadItemRow key={rec.id} rec={rec} active />
                    ))}
                  </>
                ) : null}

                {showTasks && visibleJobs.length > 0 ? (
                  <>
                    {showDownloads && totalDownloadsCount > 0 ? (
                      <div className="studio-jobs-section-label">
                        {t('jobs.tasksSection', '后台处理任务')} ({visibleJobs.length})
                      </div>
                    ) : null}
                    {visibleJobs.map((job) => {
                      const pct =
                        typeof job.progress?.percent === 'number' ? job.progress.percent : undefined;
                      const stepName =
                        typeof job.progress?.name === 'string' ? job.progress.name : '';
                      const isLocal = job.jobId.startsWith('local-');
                      return (
                        <div
                          key={job.jobId}
                          className={
                            job.status === 'running'
                              ? 'studio-job-row studio-job-row-active'
                              : 'studio-job-row'
                          }
                        >
                          <div className="studio-job-row-top">
                            <strong title={job.jobId}>{jobTitle(job, t)}</strong>
                            <StatusPill tone={JOB_STATUS_TONES[job.status] ?? 'neutral'}>
                              {t(`jobs.${job.status}`, job.status)}
                            </StatusPill>
                            {job.status === 'running' && !isLocal ? (
                              <Button
                                size="small"
                                appearance="subtle"
                                icon={<StopIcon size={12} />}
                                title={t('jobs.cancel', '取消任务')}
                                onClick={() =>
                                  void call('job.cancel', { jobId: job.jobId }).catch(() => undefined)
                                }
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
                  </>
                ) : null}

                {showDownloads && visibleFinishedDl.length > 0 ? (
                  <>
                    <div className="studio-jobs-section-label">
                      {t('gb.dl.historySection', '下载历史')} ({finishedDl.length})
                    </div>
                    {visibleFinishedDl.map((rec) => (
                      <DownloadItemRow key={rec.id} rec={rec} active={false} />
                    ))}
                  </>
                ) : null}
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}
