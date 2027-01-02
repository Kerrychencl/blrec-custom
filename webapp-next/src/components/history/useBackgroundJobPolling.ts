import { useCallback, useEffect, useRef, useState } from 'react';
import { useToast } from '../../context/ToastContext';

export type BackgroundJobStatus = 'queued' | 'running' | 'completed' | 'failed';

export interface BackgroundJobBase {
  job_id: string;
  status: BackgroundJobStatus;
  error?: string | null;
}

export function getBackgroundJobStatusStyle(
  status: BackgroundJobStatus,
  runningLabel = '處理中'
): { label: string; bg: string; color: string } {
  switch (status) {
    case 'completed':
      return { label: '已完成', bg: 'var(--ok-soft)', color: 'var(--ok)' };
    case 'running':
      return { label: runningLabel, bg: 'var(--warn-soft)', color: 'var(--warn)' };
    case 'queued':
      return { label: '排隊中', bg: 'var(--accent-soft)', color: 'var(--accent)' };
    case 'failed':
      return { label: '失敗', bg: 'var(--danger-soft)', color: 'var(--danger)' };
  }
}

interface UseBackgroundJobPollingOptions<T extends BackgroundJobBase> {
  open: boolean;
  fetchJobs: () => Promise<T[]>;
  formatCompletedMessage: (job: T) => string;
  formatFailedMessage: (job: T) => string;
  onAnyCompleted?: () => void;
  pollIntervalMs?: number;
}

export function useBackgroundJobPolling<T extends BackgroundJobBase>({
  open,
  fetchJobs,
  formatCompletedMessage,
  formatFailedMessage,
  onAnyCompleted,
  pollIntervalMs = 1200,
}: UseBackgroundJobPollingOptions<T>) {
  const { notify } = useToast();
  const [jobs, setJobs] = useState<T[]>([]);
  const [jobsLoading, setJobsLoading] = useState(false);

  const prevJobStatusRef = useRef<Map<string, BackgroundJobStatus>>(new Map());
  const fetchJobsRef = useRef(fetchJobs);
  const formatCompletedRef = useRef(formatCompletedMessage);
  const formatFailedRef = useRef(formatFailedMessage);
  const onAnyCompletedRef = useRef(onAnyCompleted);
  const notifyRef = useRef(notify);

  fetchJobsRef.current = fetchJobs;
  formatCompletedRef.current = formatCompletedMessage;
  formatFailedRef.current = formatFailedMessage;
  onAnyCompletedRef.current = onAnyCompleted;
  notifyRef.current = notify;

  const loadJobs = useCallback(async (silent = false) => {
    if (!silent) setJobsLoading(true);
    try {
      const nextJobs = await fetchJobsRef.current();

      let anyCompleted = false;
      const prevMap = prevJobStatusRef.current;
      if (prevMap.size > 0) {
        for (const job of nextJobs) {
          const prevStatus = prevMap.get(job.job_id);
          if (prevStatus && (prevStatus === 'queued' || prevStatus === 'running')) {
            if (job.status === 'completed') {
              anyCompleted = true;
              notifyRef.current(formatCompletedRef.current(job), 'success');
            } else if (job.status === 'failed') {
              notifyRef.current(formatFailedRef.current(job), 'error');
            }
          }
        }
      }

      const nextMap = new Map<string, BackgroundJobStatus>();
      for (const job of nextJobs) {
        nextMap.set(job.job_id, job.status);
      }
      prevJobStatusRef.current = nextMap;
      setJobs(nextJobs);

      if (anyCompleted) {
        onAnyCompletedRef.current?.();
      }
    } catch {
      // keep existing jobs on transient polling error
    } finally {
      if (!silent) setJobsLoading(false);
    }
  }, []);

  const trackSubmittedJob = useCallback((job: T) => {
    prevJobStatusRef.current.set(job.job_id, job.status);
    setJobs((prev) => [job, ...prev.filter((j) => j.job_id !== job.job_id)]);
  }, []);

  useEffect(() => {
    if (!open) return;
    prevJobStatusRef.current = new Map();
    void loadJobs(false);
  }, [open, loadJobs]);

  const hasActiveJobs = jobs.some(
    (j) => j.status === 'queued' || j.status === 'running'
  );

  useEffect(() => {
    if (!open || !hasActiveJobs) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void loadJobs(true);
      }
    }, pollIntervalMs);
    return () => window.clearInterval(timer);
  }, [open, hasActiveJobs, loadJobs, pollIntervalMs]);

  return {
    jobs,
    jobsLoading,
    loadJobs,
    trackSubmittedJob,
  };
}
