import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import {
  CheckCircle2,
  FileVideo,
  FolderSearch,
  Loader2,
  Play,
  RefreshCw,
  XCircle,
} from 'lucide-react';
import { api } from '../../api/client';
import { useToast } from '../../context/ToastContext';
import { basename, formatBytes, formatTimestamp } from '../../lib/format';
import type { ManualRemuxJob, RemuxScanItem, RemuxScanResponse } from '../../types/api';
import { Modal } from '../Modal';
import { stripPathQuotes } from './historyHelpers';

const STORAGE_SCAN_DIR = 'blrec_manual_remux_scan_dir';

interface ManualRemuxModalProps {
  open: boolean;
  onClose: () => void;
  onJobCompleted?: () => void;
}

function getJobStatusStyle(status: ManualRemuxJob['status']) {
  switch (status) {
    case 'completed':
      return { label: '已完成', bg: 'var(--ok-soft)', color: 'var(--ok)' };
    case 'running':
      return { label: '轉檔中', bg: 'var(--warn-soft)', color: 'var(--warn)' };
    case 'queued':
      return { label: '排隊中', bg: 'var(--accent-soft)', color: 'var(--accent)' };
    case 'failed':
      return { label: '失敗', bg: 'var(--danger-soft)', color: 'var(--danger)' };
  }
}

export function ManualRemuxModal({
  open,
  onClose,
  onJobCompleted,
}: ManualRemuxModalProps) {
  const { notify } = useToast();

  const [scanDir, setScanDir] = useState(() => {
    try {
      return localStorage.getItem(STORAGE_SCAN_DIR) || '';
    } catch {
      return '';
    }
  });
  const [recursive, setRecursive] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [scanResult, setScanResult] = useState<RemuxScanResponse | null>(null);
  const [scanError, setScanError] = useState('');

  const [sourcePath, setSourcePath] = useState('');
  const [outputDir, setOutputDir] = useState('');
  const [deleteSource, setDeleteSource] = useState(false);
  const [overwrite, setOverwrite] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState('');

  const [jobs, setJobs] = useState<ManualRemuxJob[]>([]);
  const [jobsLoading, setJobsLoading] = useState(false);

  const prevJobStatusRef = useRef<Map<string, ManualRemuxJob['status']>>(new Map());
  const lastScanParamsRef = useRef<{ dir: string; recursive: boolean } | null>(null);
  const onJobCompletedRef = useRef(onJobCompleted);
  const notifyRef = useRef(notify);
  onJobCompletedRef.current = onJobCompleted;
  notifyRef.current = notify;

  const loadJobs = useCallback(async (silent = false) => {
    if (!silent) setJobsLoading(true);
    try {
      const res = await api.getManualRemuxJobs();
      const nextJobs = res.items ?? [];

      let anyCompleted = false;
      const prevMap = prevJobStatusRef.current;
      if (prevMap.size > 0) {
        for (const job of nextJobs) {
          const prevStatus = prevMap.get(job.job_id);
          if (prevStatus && (prevStatus === 'queued' || prevStatus === 'running')) {
            if (job.status === 'completed') {
              anyCompleted = true;
              notifyRef.current(
                `轉封裝完成：${basename(job.output_path || job.source_path)}`,
                'success'
              );
            } else if (job.status === 'failed') {
              notifyRef.current(
                `轉封裝失敗（${basename(job.source_path)}）：${job.error || '未知錯誤'}`,
                'error'
              );
            }
          }
        }
      }

      const nextMap = new Map<string, ManualRemuxJob['status']>();
      for (const job of nextJobs) {
        nextMap.set(job.job_id, job.status);
      }
      prevJobStatusRef.current = nextMap;
      setJobs(nextJobs);

      if (anyCompleted) {
        onJobCompletedRef.current?.();
        const lastScan = lastScanParamsRef.current;
        if (lastScan) {
          void api
            .scanRemuxFiles(lastScan.dir, lastScan.recursive, 200)
            .then((refreshed) => setScanResult(refreshed))
            .catch(() => {});
        }
      }
    } catch {
      // keep existing jobs on transient polling error
    } finally {
      if (!silent) setJobsLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    prevJobStatusRef.current = new Map();
    setScanError('');
    setSubmitError('');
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
    }, 1200);
    return () => window.clearInterval(timer);
  }, [open, hasActiveJobs, loadJobs]);

  const handleScan = async () => {
    const cleaned = stripPathQuotes(scanDir);
    if (!cleaned) {
      setScanError('請先輸入要掃描的資料夾路徑');
      return;
    }
    setScanDir(cleaned);
    try {
      localStorage.setItem(STORAGE_SCAN_DIR, cleaned);
    } catch {
      // ignore storage error
    }
    setScanning(true);
    setScanError('');
    try {
      const res = await api.scanRemuxFiles(cleaned, recursive, 200);
      lastScanParamsRef.current = { dir: cleaned, recursive };
      setScanResult(res);
      if (res.items.length === 0) {
        notify('該資料夾中沒有找到 .flv 或 .m4s 檔案', 'info');
      } else {
        notify(`已掃描到 ${res.items.length} 個可轉封裝檔案`, 'success');
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : '掃描資料夾失敗';
      setScanError(msg);
      notify(msg, 'error');
    } finally {
      setScanning(false);
    }
  };

  const handleSelectScannedItem = (item: RemuxScanItem) => {
    setSourcePath(item.path);
    setSubmitError('');
  };

  const handleStartRemux = async (e: FormEvent) => {
    e.preventDefault();
    const cleanedSource = stripPathQuotes(sourcePath);
    const cleanedOutDir = stripPathQuotes(outputDir);
    if (!cleanedSource) {
      setSubmitError('請輸入或點選來源 .flv / .m4s 檔案路徑');
      return;
    }

    setSourcePath(cleanedSource);
    setOutputDir(cleanedOutDir);
    setSubmitting(true);
    setSubmitError('');
    try {
      const job = await api.startManualRemux({
        source_path: cleanedSource,
        output_dir: cleanedOutDir,
        delete_source: deleteSource,
        overwrite,
      });
      prevJobStatusRef.current.set(job.job_id, job.status);
      setJobs((prev) => [job, ...prev.filter((j) => j.job_id !== job.job_id)]);
      notify(`已開始轉封裝：${basename(job.source_path)}`, 'info');
    } catch (err) {
      const msg = err instanceof Error ? err.message : '啟動轉封裝失敗';
      setSubmitError(msg);
      notify(msg, 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const inputStyle = {
    background: 'var(--bg-subtle)',
    borderColor: 'var(--border-strong)',
    color: 'var(--text-primary)',
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="手動無損轉封裝 MP4"
      subtitle="支援 blrec 歷史 .m4s/.flv 與外部錄播姬 .flv 檔，直接複製影音軌不重新編碼"
      size="lg"
    >
      <div className="space-y-5">
        {/* Step 1: Folder scan */}
        <section
          className="space-y-2.5 rounded-lg border p-3.5"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-canvas)' }}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-xs font-semibold">
              <FolderSearch aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--accent)' }} />
              掃描資料夾中的 .flv / .m4s
            </h3>
            <label className="inline-flex items-center gap-1.5 text-xs" style={{ color: 'var(--text-secondary)' }}>
              <input
                type="checkbox"
                checked={recursive}
                onChange={(e) => setRecursive(e.target.checked)}
              />
              遞迴掃描深層子目錄
            </label>
          </div>

          <div className="flex flex-col gap-2 sm:flex-row">
            <input
              type="text"
              aria-label="掃描資料夾路徑"
              value={scanDir}
              onChange={(e) => {
                setScanDir(e.target.value);
                if (scanError) setScanError('');
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  void handleScan();
                }
              }}
              placeholder="輸入資料夾路徑，例如 D:\BililiveRecorder"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              className="font-mono-num min-h-[38px] min-w-0 flex-1 rounded-md border px-3 py-1.5 text-xs sm:min-h-0"
              style={inputStyle}
            />
            <button
              type="button"
              disabled={scanning}
              onClick={() => void handleScan()}
              className="inline-flex min-h-[38px] shrink-0 items-center justify-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:h-8 sm:min-h-0"
              style={{
                borderColor: 'var(--border-strong)',
                background: 'var(--bg-surface)',
                color: 'var(--text-primary)',
              }}
            >
              {scanning ? (
                <Loader2 aria-hidden="true" className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FolderSearch aria-hidden="true" className="h-3.5 w-3.5" />
              )}
              {scanning ? '掃描中...' : '掃描 .flv / .m4s'}
            </button>
          </div>

          {scanError && (
            <p role="alert" className="m-0 text-xs" style={{ color: 'var(--danger)' }}>
              {scanError}
            </p>
          )}

          {scanResult && (
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                <span>
                  找到 {scanResult.items.length} 個檔案（點選即可帶入下方來源路徑）
                </span>
                {scanResult.truncated && (
                  <span style={{ color: 'var(--warn)' }}>
                    結果超過上限，僅顯示前 {scanResult.items.length} 筆
                  </span>
                )}
              </div>

              {scanResult.items.length === 0 ? (
                <div
                  className="rounded-md border px-3 py-4 text-center text-xs"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    background: 'var(--bg-surface)',
                    color: 'var(--text-muted)',
                  }}
                >
                  此資料夾內沒有找到 .flv 或 .m4s 檔案。
                </div>
              ) : (
                <div
                  className="scroller max-h-48 divide-y overflow-y-auto rounded-md border"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    background: 'var(--bg-surface)',
                  }}
                >
                  {scanResult.items.map((item) => {
                    const selected = stripPathQuotes(sourcePath) === item.path;
                    return (
                      <button
                        key={item.path}
                        type="button"
                        onClick={() => handleSelectScannedItem(item)}
                        className="flex w-full flex-col gap-1 px-3 py-2 text-left text-xs transition-colors hover:bg-[var(--bg-hover)] sm:flex-row sm:items-center sm:justify-between"
                        style={{
                          borderColor: 'var(--border-subtle)',
                          background: selected ? 'var(--accent-soft)' : undefined,
                        }}
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span
                              className="font-mono-num rounded px-1.5 py-0.5 text-[11px] font-semibold uppercase"
                              style={{
                                background: 'var(--bg-subtle)',
                                color: 'var(--text-secondary)',
                              }}
                            >
                              {item.ext.replace(/^\./, '')}
                            </span>
                            <span
                              className="font-mono-num truncate font-medium"
                              style={{ color: 'var(--text-primary)' }}
                              title={item.path}
                            >
                              {item.name}
                            </span>
                            {item.has_mp4 && (
                              <span
                                className="rounded px-1.5 py-0.5 text-[11px] font-medium"
                                style={{ background: 'var(--ok-soft)', color: 'var(--ok)' }}
                              >
                                已有 .mp4
                              </span>
                            )}
                          </div>
                          <div
                            className="font-mono-num mt-0.5 truncate text-[11px]"
                            style={{ color: 'var(--text-muted)' }}
                            title={item.dir}
                          >
                            {item.dir}
                          </div>
                        </div>

                        <div
                          className="font-mono-num shrink-0 text-right text-[11px]"
                          style={{ color: 'var(--text-secondary)' }}
                        >
                          <div>{formatBytes(item.size)}</div>
                          <div style={{ color: 'var(--text-muted)' }}>
                            {formatTimestamp(item.mtime)}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </section>

        {/* Step 2: Manual Remux Form */}
        <form onSubmit={handleStartRemux} className="space-y-3">
          <div>
            <label
              htmlFor="manual-remux-source"
              className="mb-1 block text-xs font-medium"
              style={{ color: 'var(--text-secondary)' }}
            >
              來源檔案路徑（.flv 或 .m4s）
            </label>
            <input
              id="manual-remux-source"
              type="text"
              required
              value={sourcePath}
              onChange={(e) => {
                setSourcePath(e.target.value);
                if (submitError) setSubmitError('');
              }}
              placeholder="可直接貼上單一檔案路徑，或由上方掃描清單點選帶入"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              className="font-mono-num min-h-[38px] w-full rounded-md border px-3 py-1.5 text-xs sm:min-h-0"
              style={inputStyle}
            />
          </div>

          <div>
            <label
              htmlFor="manual-remux-outdir"
              className="mb-1 block text-xs font-medium"
              style={{ color: 'var(--text-secondary)' }}
            >
              輸出目錄（選填）
            </label>
            <input
              id="manual-remux-outdir"
              type="text"
              value={outputDir}
              onChange={(e) => {
                setOutputDir(e.target.value);
                if (submitError) setSubmitError('');
              }}
              placeholder="留空＝輸出到原檔案同目錄；填入如 E:\Output 可直接跨槽無損輸出"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              className="font-mono-num min-h-[38px] w-full rounded-md border px-3 py-1.5 text-xs sm:min-h-0"
              style={inputStyle}
            />
          </div>

          <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center sm:gap-x-6">
            <label className="inline-flex items-center gap-2 text-xs font-medium">
              <input
                type="checkbox"
                checked={deleteSource}
                onChange={(e) => setDeleteSource(e.target.checked)}
              />
              <span>轉檔成功後刪除原檔</span>
              <span className="font-normal" style={{ color: 'var(--text-muted)' }}>
                （.m4s 會連同 .m3u8 / .meta.json 一併清理）
              </span>
            </label>

            <label className="inline-flex items-center gap-2 text-xs font-medium">
              <input
                type="checkbox"
                checked={overwrite}
                onChange={(e) => setOverwrite(e.target.checked)}
              />
              <span>覆蓋已存在的同名 .mp4</span>
            </label>
          </div>

          {submitError && (
            <div
              role="alert"
              className="rounded-md border px-3 py-2 text-xs"
              style={{
                background: 'var(--danger-soft)',
                borderColor: 'var(--danger)',
                color: 'var(--danger)',
              }}
            >
              {submitError}
            </div>
          )}

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={submitting || !sourcePath.trim()}
              className="inline-flex min-h-[40px] w-full items-center justify-center gap-1.5 rounded-md px-4 text-xs font-semibold text-white transition-opacity disabled:opacity-45 sm:h-8 sm:min-h-0 sm:w-auto"
              style={{ background: 'var(--accent-strong)' }}
            >
              {submitting ? (
                <Loader2 aria-hidden="true" className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play aria-hidden="true" className="h-3.5 w-3.5" />
              )}
              {submitting ? '送出中...' : '開始轉封裝'}
            </button>
          </div>
        </form>

        {/* Step 3: Job Queue */}
        <section
          className="space-y-2 border-t pt-4"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-xs font-semibold">
              <FileVideo aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--accent)' }} />
              近期手動轉封裝佇列（{jobs.length}）
            </h3>
            <button
              type="button"
              disabled={jobsLoading}
              onClick={() => void loadJobs(false)}
              className="inline-flex h-7 items-center gap-1 rounded border px-2 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
              style={{
                borderColor: 'var(--border-strong)',
                color: 'var(--text-secondary)',
              }}
            >
              <RefreshCw
                aria-hidden="true"
                className={`h-3 w-3 ${jobsLoading ? 'animate-spin' : ''}`}
              />
              刷新
            </button>
          </div>

          {jobs.length === 0 ? (
            <div
              className="rounded-md border px-3 py-5 text-center text-xs"
              style={{
                borderColor: 'var(--border-subtle)',
                background: 'var(--bg-canvas)',
                color: 'var(--text-muted)',
              }}
            >
              目前尚無手動轉封裝任務紀錄。
            </div>
          ) : (
            <div
              className="scroller max-h-56 divide-y overflow-y-auto rounded-md border"
              style={{
                borderColor: 'var(--border-subtle)',
                background: 'var(--bg-canvas)',
              }}
            >
              {jobs.map((job) => {
                const st = getJobStatusStyle(job.status);
                const pct = Math.max(
                  0,
                  Math.min(100, Math.round((job.progress || 0) * 100))
                );
                const isActive = job.status === 'queued' || job.status === 'running';
                return (
                  <div
                    key={job.job_id}
                    className="space-y-1.5 px-3 py-2.5 text-xs"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex min-w-0 flex-1 items-center gap-1.5">
                        {job.status === 'completed' ? (
                          <CheckCircle2
                            aria-hidden="true"
                            className="h-3.5 w-3.5 shrink-0"
                            style={{ color: 'var(--ok)' }}
                          />
                        ) : job.status === 'failed' ? (
                          <XCircle
                            aria-hidden="true"
                            className="h-3.5 w-3.5 shrink-0"
                            style={{ color: 'var(--danger)' }}
                          />
                        ) : (
                          <Loader2
                            aria-hidden="true"
                            className="h-3.5 w-3.5 shrink-0 animate-spin"
                            style={{ color: st.color }}
                          />
                        )}
                        <span
                          className="font-mono-num truncate font-medium"
                          style={{ color: 'var(--text-primary)' }}
                          title={job.source_path}
                        >
                          {basename(job.source_path)}
                        </span>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        {job.delete_source && (
                          <span
                            className="rounded px-1.5 py-0.5 text-[11px]"
                            style={{
                              background: 'var(--bg-subtle)',
                              color: 'var(--text-muted)',
                            }}
                          >
                            刪原檔
                          </span>
                        )}
                        <span
                          className="rounded px-1.5 py-0.5 text-[11px] font-semibold"
                          style={{ background: st.bg, color: st.color }}
                        >
                          {st.label}
                          {job.status === 'running' ? ` ${pct}%` : ''}
                        </span>
                      </div>
                    </div>

                    <div
                      className="font-mono-num truncate text-[11px]"
                      style={{ color: 'var(--text-muted)' }}
                      title={job.output_path}
                    >
                      輸出：{job.output_path}
                    </div>

                    {isActive && (
                      <div
                        className="h-1.5 w-full overflow-hidden rounded-full"
                        style={{ background: 'var(--bg-subtle)' }}
                      >
                        <div
                          className="h-full rounded-full transition-all duration-300"
                          style={{
                            width: `${job.status === 'queued' ? 8 : Math.max(4, pct)}%`,
                            background: 'var(--warn)',
                          }}
                        />
                      </div>
                    )}

                    {job.error && (
                      <div className="break-words text-[11px]" style={{ color: 'var(--danger)' }}>
                        錯誤：{job.error}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>
    </Modal>
  );
}
