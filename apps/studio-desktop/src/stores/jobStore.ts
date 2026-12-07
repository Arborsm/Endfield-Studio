/** Central job/log stream state, fed by backend notifications. */
import { create } from 'zustand';

export interface JobEntry {
  jobId: string;
  kind: string;
  label: string;
  status: 'running' | 'done' | 'error' | 'cancelled';
  progress?: Record<string, unknown>;
  error?: string;
  artifacts?: Record<string, string>;
}

export interface LogLine {
  jobId: string;
  line: string;
  at: number;
}

interface JobState {
  jobs: Record<string, JobEntry>;
  order: string[];
  logs: LogLine[];
  upsertJob: (entry: Partial<JobEntry> & { jobId: string }) => void;
  appendLogs: (jobId: string, lines: string[]) => void;
  removeJobs: (jobIds: string[]) => void;
  clearLogs: () => void;
}

const LOG_LIMIT = 5000;

export const useJobStore = create<JobState>((set) => ({
  jobs: {},
  order: [],
  logs: [],
  upsertJob: (entry) =>
    set((state) => {
      const existing = state.jobs[entry.jobId];
      const merged: JobEntry = {
        ...existing,
        ...entry,
        kind: entry.kind ?? existing?.kind ?? '',
        label: entry.label ?? existing?.label ?? '',
        status: entry.status ?? existing?.status ?? 'running',
      };
      return {
        jobs: { ...state.jobs, [entry.jobId]: merged },
        order: existing ? state.order : [entry.jobId, ...state.order],
      };
    }),
  appendLogs: (jobId, lines) =>
    set((state) => {
      const at = Date.now();
      const next = [...state.logs, ...lines.map((line) => ({ jobId, line, at }))];
      return {
        logs: next.length > LOG_LIMIT ? next.slice(next.length - LOG_LIMIT) : next,
      };
    }),
  removeJobs: (jobIds) =>
    set((state) => {
      const remove = new Set(jobIds);
      const jobs = Object.fromEntries(
        Object.entries(state.jobs).filter(([jobId]) => !remove.has(jobId)),
      );
      return {
        jobs,
        order: state.order.filter((jobId) => !remove.has(jobId)),
      };
    }),
  clearLogs: () => set({ logs: [] }),
}));
