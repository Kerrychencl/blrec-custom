import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../../api/client';
import { useToast } from '../../context/ToastContext';
import { basename } from '../../lib/format';
import type { ManualRemuxJob } from '../../types/api';
import { normalizePathKey } from './historyHelpers';

export function useInlineRemux(onCompleted?: (job: ManualRemuxJob) => void) {
  const { notify } = useToast();
  const [activeJobsByPath, setActiveJobsByPath] = useState<Map<string, ManualRemuxJob>>(
    () => new Map()
  );
  const [submittingPaths, setSubmittingPaths] = useState<Set<string>>(() => new Set());
  const trackedJobIdsRef = useRef<Set<string>>(new Set());
  const onCompletedRef = useRef(onCompleted);
  const notifyRef = useRef(notify);
  onCompletedRef.current = onCompleted;
  notifyRef.current = notify;

  const hasActive = activeJobsByPath.size > 0;

  const pollJobs = useCallback(async () => {
    if (trackedJobIdsRef.current.size === 0) return;
    try {
      const res = await api.getManualRemuxJobs();
      const jobs = res.items ?? [];
      const nextActive = new Map<string, ManualRemuxJob>();
      const finishedJobs: ManualRemuxJob[] = [];

      for (const job of jobs) {
        if (!trackedJobIdsRef.current.has(job.job_id)) continue;
        if (job.status === 'queued' || job.status === 'running') {
          nextActive.set(normalizePathKey(job.source_path), job);
        } else {
          trackedJobIdsRef.current.delete(job.job_id);
          finishedJobs.push(job);
        }
      }

      setActiveJobsByPath(nextActive);

      for (const job of finishedJobs) {
        if (job.status === 'completed') {
          notifyRef.current(
            `補轉 MP4 完成：${basename(job.output_path || job.source_path)}`,
            'success'
          );
          onCompletedRef.current?.(job);
        } else if (job.status === 'failed') {
          notifyRef.current(
            `補轉 MP4 失敗（${basename(job.source_path)}）：${job.error || '未知錯誤'}`,
            'error'
          );
        }
      }
    } catch {
      // ignore transient polling error
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const res = await api.getManualRemuxJobs();
        if (cancelled) return;
        const activeJobs = (res.items ?? []).filter(
          (job) => job.status === 'queued' || job.status === 'running'
        );
        if (activeJobs.length === 0) return;

        for (const job of activeJobs) {
          trackedJobIdsRef.current.add(job.job_id);
        }
        setActiveJobsByPath((prev) => {
          const next = new Map(prev);
          for (const job of activeJobs) {
            const key = normalizePathKey(job.source_path);
            if (!next.has(key)) {
              next.set(key, job);
            }
          }
          return next;
        });
      } catch {
        // ignore transient hydration error
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!hasActive) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void pollJobs();
      }
    }, 1200);
    return () => window.clearInterval(timer);
  }, [hasActive, pollJobs]);

  const startRemuxFile = useCallback(async (sourcePath: string) => {
    const key = normalizePathKey(sourcePath);
    setSubmittingPaths((prev) => new Set(prev).add(key));
    try {
      const job = await api.startManualRemux({
        source_path: sourcePath,
        output_dir: '',
        delete_source: false,
        overwrite: false,
      });
      if (job.status === 'queued' || job.status === 'running') {
        trackedJobIdsRef.current.add(job.job_id);
        setActiveJobsByPath((prev) => {
          const next = new Map(prev);
          next.set(key, job);
          return next;
        });
        notifyRef.current(`已加入轉封裝佇列：${basename(sourcePath)}`, 'info');
      } else if (job.status === 'completed') {
        notifyRef.current(
          `補轉 MP4 完成：${basename(job.output_path || job.source_path)}`,
          'success'
        );
        onCompletedRef.current?.(job);
      } else if (job.status === 'failed') {
        notifyRef.current(
          `補轉 MP4 失敗（${basename(sourcePath)}）：${job.error || '未知錯誤'}`,
          'error'
        );
      }
    } catch (err) {
      notifyRef.current(
        err instanceof Error ? err.message : '啟動補轉 MP4 失敗',
        'error'
      );
    } finally {
      setSubmittingPaths((prev) => {
        const next = new Set(prev);
        next.delete(key);
        return next;
      });
    }
  }, []);

  return {
    activeJobsByPath,
    submittingPaths,
    startRemuxFile,
  };
}
