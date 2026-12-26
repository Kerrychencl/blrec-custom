import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  FileVideo,
  FolderSearch,
  Layers,
  Loader2,
  MessageSquareText,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  XCircle,
} from 'lucide-react';
import { api } from '../../api/client';
import { useToast } from '../../context/ToastContext';
import { basename, formatBytes, formatDuration, formatTimestamp } from '../../lib/format';
import type {
  ManualMergeJob,
  MergeProbeResponse,
  MergeScanItem,
  MergeScanResponse,
} from '../../types/api';
import { Modal } from '../Modal';
import { normalizePathKey, stripPathQuotes } from './historyHelpers';

const STORAGE_SCAN_DIR = 'blrec_manual_merge_scan_dir';

interface ManualMergeModalProps {
  open: boolean;
  onClose: () => void;
  initialPaths?: string[];
  onJobCompleted?: () => void;
}

function getMergeJobStatusStyle(status: ManualMergeJob['status']) {
  switch (status) {
    case 'completed':
      return { label: '已完成', bg: 'var(--ok-soft)', color: 'var(--ok)' };
    case 'running':
      return { label: '合併中', bg: 'var(--warn-soft)', color: 'var(--warn)' };
    case 'queued':
      return { label: '排隊中', bg: 'var(--accent-soft)', color: 'var(--accent)' };
    case 'failed':
      return { label: '失敗', bg: 'var(--danger-soft)', color: 'var(--danger)' };
  }
}

export function ManualMergeModal({
  open,
  onClose,
  initialPaths,
  onJobCompleted,
}: ManualMergeModalProps) {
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
  const [scanResult, setScanResult] = useState<MergeScanResponse | null>(null);
  const [scanError, setScanError] = useState('');

  const [selectedPaths, setSelectedPaths] = useState<string[]>([]);
  const [manualInput, setManualInput] = useState('');
  const [outputDir, setOutputDir] = useState('');
  const [outputName, setOutputName] = useState('');
  const [mergeDanmaku, setMergeDanmaku] = useState(true);
  const [overwrite, setOverwrite] = useState(false);

  const [probing, setProbing] = useState(false);
  const [probeResult, setProbeResult] = useState<MergeProbeResponse | null>(null);
  const [probeError, setProbeError] = useState('');

  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState('');

  const [jobs, setJobs] = useState<ManualMergeJob[]>([]);
  const [jobsLoading, setJobsLoading] = useState(false);

  const prevJobStatusRef = useRef<Map<string, ManualMergeJob['status']>>(new Map());
  const onJobCompletedRef = useRef(onJobCompleted);
  const notifyRef = useRef(notify);
  onJobCompletedRef.current = onJobCompleted;
  notifyRef.current = notify;

  const loadJobs = useCallback(async (silent = false) => {
    if (!silent) setJobsLoading(true);
    try {
      const res = await api.getManualMergeJobs();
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
                `合併完成：${basename(job.output_path)}`,
                'success'
              );
            } else if (job.status === 'failed') {
              notifyRef.current(
                `合併失敗：${job.error || '未知錯誤'}`,
                'error'
              );
            }
          }
        }
      }

      const nextMap = new Map<string, ManualMergeJob['status']>();
      for (const job of nextJobs) {
        nextMap.set(job.job_id, job.status);
      }
      prevJobStatusRef.current = nextMap;
      setJobs(nextJobs);

      if (anyCompleted) {
        onJobCompletedRef.current?.();
      }
    } catch {
      // keep existing jobs on transient polling error
    } finally {
      if (!silent) setJobsLoading(false);
    }
  }, []);

  const runProbe = useCallback(
    async (paths: string[], outDir: string, outName: string) => {
      if (paths.length < 2) {
        setProbeResult(null);
        setProbeError('請至少選擇 2 個分段檔案再執行預檢');
        return;
      }
      setProbing(true);
      setProbeError('');
      setSubmitError('');
      try {
        const res = await api.probeMergePlan({
          source_paths: paths,
          output_dir: stripPathQuotes(outDir),
          output_name: stripPathQuotes(outName),
        });
        setProbeResult(res);
      } catch (err) {
        const msg = err instanceof Error ? err.message : '預檢失敗';
        setProbeResult(null);
        setProbeError(msg);
      } finally {
        setProbing(false);
      }
    },
    []
  );

  useEffect(() => {
    if (!open) return;
    prevJobStatusRef.current = new Map();
    setScanError('');
    setProbeError('');
    setSubmitError('');
    void loadJobs(false);

    if (initialPaths && initialPaths.length > 0) {
      const cleaned = initialPaths
        .map((p) => stripPathQuotes(p))
        .filter((p) => p.length > 0);
      setSelectedPaths(cleaned);
      setOutputDir('');
      setOutputName('');
      setProbeResult(null);
      if (cleaned.length >= 2) {
        void runProbe(cleaned, '', '');
      }
    } else {
      setSelectedPaths([]);
      setOutputDir('');
      setOutputName('');
      setProbeResult(null);
      setProbeError('');
      setSubmitError('');
    }
  }, [open, initialPaths, loadJobs, runProbe]);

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
      const res = await api.scanMergeFiles(cleaned, recursive, 200);
      setScanResult(res);
      if (res.items.length === 0) {
        notify('該資料夾中沒有找到 .mp4 / .flv / .m4s 檔案', 'info');
      } else {
        notify(`已掃描到 ${res.items.length} 個媒體檔案`, 'success');
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : '掃描資料夾失敗';
      setScanError(msg);
      notify(msg, 'error');
    } finally {
      setScanning(false);
    }
  };

  const handleToggleScannedItem = (item: MergeScanItem) => {
    const key = normalizePathKey(item.path);
    setSelectedPaths((prev) => {
      const exists = prev.some((p) => normalizePathKey(p) === key);
      if (exists) {
        return prev.filter((p) => normalizePathKey(p) !== key);
      }
      return [...prev, item.path];
    });
    setProbeResult(null);
    setProbeError('');
    setSubmitError('');
  };

  const handleAddManualPath = () => {
    const cleaned = stripPathQuotes(manualInput);
    if (!cleaned) return;
    const key = normalizePathKey(cleaned);
    if (selectedPaths.some((p) => normalizePathKey(p) === key)) {
      notify('該檔案已在合併清單中', 'info');
      return;
    }
    setSelectedPaths((prev) => [...prev, cleaned]);
    setManualInput('');
    setProbeResult(null);
    setProbeError('');
    setSubmitError('');
  };

  const handleMoveSegment = (idx: number, delta: -1 | 1) => {
    const target = idx + delta;
    if (target < 0 || target >= selectedPaths.length) return;
    setSelectedPaths((prev) => {
      const next = [...prev];
      const [moved] = next.splice(idx, 1);
      next.splice(target, 0, moved);
      return next;
    });
    setProbeResult(null);
    setProbeError('');
  };

  const handleRemoveSegment = (idx: number) => {
    setSelectedPaths((prev) => prev.filter((_, i) => i !== idx));
    setProbeResult(null);
    setProbeError('');
  };

  const handleSubmitMerge = async (e: FormEvent) => {
    e.preventDefault();
    if (selectedPaths.length < 2) {
      setSubmitError('請至少選擇 2 個分段檔案');
      return;
    }
    if (!probeResult?.compatible) {
      setSubmitError('請先通過相容性預檢再開始無損合併');
      return;
    }

    const cleanedOutDir = stripPathQuotes(outputDir);
    const cleanedOutName = stripPathQuotes(outputName);
    setOutputDir(cleanedOutDir);
    setOutputName(cleanedOutName);
    setSubmitting(true);
    setSubmitError('');
    try {
      const job = await api.startManualMerge({
        source_paths: selectedPaths,
        output_dir: cleanedOutDir,
        output_name: cleanedOutName,
        merge_danmaku: mergeDanmaku,
        overwrite,
      });
      prevJobStatusRef.current.set(job.job_id, job.status);
      setJobs((prev) => [job, ...prev.filter((j) => j.job_id !== job.job_id)]);
      notify(`已建立無損合併任務：${basename(job.output_path)}`, 'info');
    } catch (err) {
      const msg = err instanceof Error ? err.message : '建立合併任務失敗';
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

  const selectedKeySet = new Set(selectedPaths.map((p) => normalizePathKey(p)));

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="手動無損合併分段"
      subtitle="將同規格分段影片無損拼接，並依各段影片實際時長自動平移合併同名彈幕 .xml（絕不刪改原檔）"
      size="lg"
    >
      <div className="space-y-5">
        {/* Step 1: Folder Scan */}
        <section
          className="space-y-2.5 rounded-lg border p-3.5"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-canvas)' }}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-xs font-semibold">
              <FolderSearch aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--accent)' }} />
              掃描資料夾挑選分段影片（.mp4 / .flv / .m4s）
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
              {scanning ? '掃描中...' : '掃描媒體檔'}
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
                  找到 {scanResult.items.length} 個檔案（點選可加入／移出下方合併清單）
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
                  此資料夾內沒有找到可合併的 .mp4 / .flv / .m4s 檔案。
                </div>
              ) : (
                <div
                  className="scroller max-h-44 divide-y overflow-y-auto rounded-md border"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    background: 'var(--bg-surface)',
                  }}
                >
                  {scanResult.items.map((item) => {
                    const selected = selectedKeySet.has(normalizePathKey(item.path));
                    return (
                      <button
                        key={item.path}
                        type="button"
                        onClick={() => handleToggleScannedItem(item)}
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
                            {item.has_xml && (
                              <span
                                className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[11px] font-medium"
                                style={{ background: 'var(--ok-soft)', color: 'var(--ok)' }}
                              >
                                <MessageSquareText aria-hidden="true" className="h-3 w-3" />
                                有彈幕
                              </span>
                            )}
                            {selected && (
                              <span
                                className="rounded px-1.5 py-0.5 text-[11px] font-semibold"
                                style={{ background: 'var(--accent)', color: '#fff' }}
                              >
                                已選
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

        {/* Step 2: Selected Segments & Ordering */}
        <section
          className="space-y-2.5 rounded-lg border p-3.5"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-canvas)' }}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-xs font-semibold">
              <Layers aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--accent)' }} />
              已選分段順序（{selectedPaths.length} 支）
            </h3>
            <div className="flex items-center gap-2">
              {selectedPaths.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    setSelectedPaths([]);
                    setProbeResult(null);
                    setProbeError('');
                  }}
                  className="rounded border px-2 py-0.5 text-[11px] font-medium transition-colors hover:bg-[var(--bg-hover)]"
                  style={{ borderColor: 'var(--border-strong)', color: 'var(--text-secondary)' }}
                >
                  清空清單
                </button>
              )}
              <button
                type="button"
                disabled={probing || selectedPaths.length < 2}
                onClick={() => void runProbe(selectedPaths, outputDir, outputName)}
                className="inline-flex h-7 items-center gap-1 rounded px-2.5 text-xs font-semibold text-white transition-opacity disabled:opacity-45"
                style={{ background: 'var(--accent-strong)' }}
              >
                {probing ? (
                  <Loader2 aria-hidden="true" className="h-3 w-3 animate-spin" />
                ) : (
                  <ShieldCheck aria-hidden="true" className="h-3 w-3" />
                )}
                {probing ? '預檢中...' : '檢查相容性'}
              </button>
            </div>
          </div>

          <div className="flex flex-col gap-2 sm:flex-row">
            <input
              type="text"
              aria-label="手動加入分段檔案路徑"
              value={manualInput}
              onChange={(e) => setManualInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  handleAddManualPath();
                }
              }}
              placeholder="手動貼上單一分段路徑（自動去除前後引號），按 Enter 或點加入"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              className="font-mono-num min-h-[36px] min-w-0 flex-1 rounded-md border px-3 py-1.5 text-xs sm:min-h-0"
              style={inputStyle}
            />
            <button
              type="button"
              onClick={handleAddManualPath}
              disabled={!manualInput.trim()}
              className="inline-flex min-h-[36px] shrink-0 items-center justify-center gap-1 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-45 sm:h-8 sm:min-h-0"
              style={{
                borderColor: 'var(--border-strong)',
                background: 'var(--bg-surface)',
                color: 'var(--text-primary)',
              }}
            >
              <Plus aria-hidden="true" className="h-3.5 w-3.5" />
              加入
            </button>
          </div>

          {selectedPaths.length === 0 ? (
            <div
              className="rounded-md border px-3 py-4 text-center text-xs"
              style={{
                borderColor: 'var(--border-subtle)',
                background: 'var(--bg-surface)',
                color: 'var(--text-muted)',
              }}
            >
              尚未選擇分段檔案，請從上方掃描結果勾選或手動加入至少 2 支影片。
            </div>
          ) : (
            <div
              className="scroller max-h-48 divide-y overflow-y-auto rounded-md border"
              style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}
            >
              {selectedPaths.map((path, idx) => (
                <div
                  key={`${path}-${idx}`}
                  className="flex items-center justify-between gap-2 px-3 py-1.5 text-xs"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <div className="flex min-w-0 flex-1 items-center gap-2">
                    <span
                      className="font-mono-num inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-[11px] font-semibold"
                      style={{ background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }}
                    >
                      {idx + 1}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div
                        className="font-mono-num truncate font-medium"
                        style={{ color: 'var(--text-primary)' }}
                        title={path}
                      >
                        {basename(path)}
                      </div>
                      <div
                        className="font-mono-num truncate text-[11px]"
                        style={{ color: 'var(--text-muted)' }}
                        title={path}
                      >
                        {path}
                      </div>
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <button
                      type="button"
                      title="上移"
                      disabled={idx === 0}
                      onClick={() => handleMoveSegment(idx, -1)}
                      className="rounded border p-1 transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-35"
                      style={{ borderColor: 'var(--border-strong)', color: 'var(--text-secondary)' }}
                    >
                      <ArrowUp aria-hidden="true" className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      title="下移"
                      disabled={idx === selectedPaths.length - 1}
                      onClick={() => handleMoveSegment(idx, 1)}
                      className="rounded border p-1 transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-35"
                      style={{ borderColor: 'var(--border-strong)', color: 'var(--text-secondary)' }}
                    >
                      <ArrowDown aria-hidden="true" className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      title="移除"
                      onClick={() => handleRemoveSegment(idx)}
                      className="rounded border p-1 transition-colors hover:bg-[var(--bg-hover)]"
                      style={{ borderColor: 'var(--border-strong)', color: 'var(--danger)' }}
                    >
                      <Trash2 aria-hidden="true" className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Probe Error or Result */}
          {probeError && (
            <div
              role="alert"
              className="rounded-md border px-3 py-2 text-xs"
              style={{
                background: 'var(--danger-soft)',
                borderColor: 'var(--danger)',
                color: 'var(--danger)',
              }}
            >
              {probeError}
            </div>
          )}

          {probeResult && (
            <div className="space-y-2.5 pt-1">
              {/* Green or Red Compatibility Status */}
              {probeResult.compatible ? (
                <div
                  className="flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs"
                  style={{
                    background: 'var(--ok-soft)',
                    borderColor: 'var(--ok)',
                    color: 'var(--ok)',
                  }}
                >
                  <span className="inline-flex items-center gap-1.5 font-semibold">
                    <ShieldCheck aria-hidden="true" className="h-4 w-4 shrink-0" />
                    規格相容，可無損合併
                  </span>
                  <span className="font-mono-num text-[11px]">
                    預估總時長 {formatDuration(probeResult.total_duration_sec)} · 總大小{' '}
                    {formatBytes(probeResult.total_size)} · 彈幕 {probeResult.xml_count}/
                    {probeResult.segments.length} 段
                  </span>
                </div>
              ) : (
                <div
                  role="alert"
                  className="space-y-1 rounded-md border px-3 py-2 text-xs"
                  style={{
                    background: 'var(--danger-soft)',
                    borderColor: 'var(--danger)',
                    color: 'var(--danger)',
                  }}
                >
                  <div className="flex items-center gap-1.5 font-semibold">
                    <ShieldAlert aria-hidden="true" className="h-4 w-4 shrink-0" />
                    規格不相容，已攔截
                  </div>
                  <ul className="m-0 list-disc space-y-0.5 pl-5 text-[11px]">
                    {probeResult.errors.map((err, i) => (
                      <li key={i}>{err}</li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Yellow Warnings */}
              {probeResult.warnings.length > 0 && (
                <div
                  className="space-y-1 rounded-md border px-3 py-2 text-xs"
                  style={{
                    background: 'var(--warn-soft)',
                    borderColor: 'var(--warn)',
                    color: 'var(--warn)',
                  }}
                >
                  <div className="flex items-center gap-1.5 font-semibold">
                    <AlertTriangle aria-hidden="true" className="h-3.5 w-3.5 shrink-0" />
                    注意事項
                  </div>
                  <ul className="m-0 list-disc space-y-0.5 pl-5 text-[11px]">
                    {probeResult.warnings.map((w, i) => (
                      <li key={i}>{w}</li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Probed Segment Specs */}
              <div
                className="scroller max-h-48 divide-y overflow-y-auto rounded-md border text-[11px]"
                style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}
              >
                {probeResult.segments.map((seg, idx) => (
                  <div
                    key={seg.path}
                    className="flex flex-col gap-1 px-3 py-2 sm:flex-row sm:items-center sm:justify-between"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-mono-num font-semibold" style={{ color: 'var(--text-secondary)' }}>
                          #{idx + 1}
                        </span>
                        <span
                          className="font-mono-num truncate font-medium"
                          style={{ color: 'var(--text-primary)' }}
                          title={seg.path}
                        >
                          {seg.name}
                        </span>
                        {seg.has_xml ? (
                          <span
                            className="rounded px-1.5 py-0.5 text-[10px] font-medium"
                            style={{ background: 'var(--ok-soft)', color: 'var(--ok)' }}
                          >
                            有 .xml
                          </span>
                        ) : (
                          <span
                            className="rounded px-1.5 py-0.5 text-[10px]"
                            style={{ background: 'var(--bg-subtle)', color: 'var(--text-muted)' }}
                          >
                            無 .xml
                          </span>
                        )}
                      </div>
                      <div className="font-mono-num mt-0.5 flex flex-wrap gap-x-3 gap-y-0.5" style={{ color: 'var(--text-muted)' }}>
                        <span>
                          視訊：{seg.video_codec || '無'}
                          {seg.width && seg.height ? ` ${seg.width}x${seg.height}` : ''}
                          {seg.pix_fmt ? ` (${seg.pix_fmt})` : ''}
                        </span>
                        <span>
                          音訊：
                          {seg.audio_codec
                            ? `${seg.audio_codec} ${seg.sample_rate ?? '?'}Hz ${seg.channels ?? '?'}ch`
                            : '無音軌'}
                        </span>
                        {seg.av_drift_sec >= 0.5 && (
                          <span style={{ color: 'var(--warn)' }}>
                            音畫差 {seg.av_drift_sec.toFixed(2)}s
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="font-mono-num shrink-0 text-right" style={{ color: 'var(--text-secondary)' }}>
                      <div>{formatDuration(seg.duration_sec)}</div>
                      <div style={{ color: 'var(--text-muted)' }}>{formatBytes(seg.size)}</div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        {/* Step 3: Output Options & Submit */}
        <form onSubmit={handleSubmitMerge} className="space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label
                htmlFor="manual-merge-outdir"
                className="mb-1 block text-xs font-medium"
                style={{ color: 'var(--text-secondary)' }}
              >
                輸出目錄（選填）
              </label>
              <input
                id="manual-merge-outdir"
                type="text"
                value={outputDir}
                onChange={(e) => {
                  setOutputDir(e.target.value);
                  setProbeResult(null);
                  setProbeError('');
                  if (submitError) setSubmitError('');
                }}
                placeholder="留空同第一段目錄"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                className="font-mono-num min-h-[36px] w-full rounded-md border px-3 py-1.5 text-xs sm:min-h-0"
                style={inputStyle}
              />
            </div>

            <div>
              <label
                htmlFor="manual-merge-outname"
                className="mb-1 block text-xs font-medium"
                style={{ color: 'var(--text-secondary)' }}
              >
                輸出檔名（選填）
              </label>
              <input
                id="manual-merge-outname"
                type="text"
                value={outputName}
                onChange={(e) => {
                  setOutputName(e.target.value);
                  setProbeResult(null);
                  setProbeError('');
                  if (submitError) setSubmitError('');
                }}
                placeholder="留空預設於第一段檔名後加 _merged"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                className="font-mono-num min-h-[36px] w-full rounded-md border px-3 py-1.5 text-xs sm:min-h-0"
                style={inputStyle}
              />
            </div>
          </div>

          {probeResult?.suggested_output_path && (
            <div
              className="font-mono-num truncate rounded border px-2.5 py-1.5 text-[11px]"
              style={{
                borderColor: 'var(--border-subtle)',
                background: 'var(--bg-canvas)',
                color: 'var(--text-muted)',
              }}
              title={probeResult.suggested_output_path}
            >
              預計輸出：{probeResult.suggested_output_path}
            </div>
          )}

          <div className="flex flex-col gap-2">
            <label className="inline-flex items-center gap-2 text-xs font-medium">
              <input
                type="checkbox"
                checked={mergeDanmaku}
                onChange={(e) => setMergeDanmaku(e.target.checked)}
              />
              <span>同時合併同名彈幕 XML（依前段影片時長自動平移）</span>
            </label>

            <label className="inline-flex items-center gap-2 text-xs font-medium">
              <input
                type="checkbox"
                checked={overwrite}
                onChange={(e) => setOverwrite(e.target.checked)}
              />
              <span>若同名輸出檔已存在則覆寫</span>
              <span className="font-normal" style={{ color: 'var(--text-muted)' }}>
                （絕不刪除或改動任何原始分段檔）
              </span>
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
              disabled={submitting || !probeResult?.compatible || selectedPaths.length < 2}
              className="inline-flex min-h-[40px] w-full items-center justify-center gap-1.5 rounded-md px-4 text-xs font-semibold text-white transition-opacity disabled:opacity-45 sm:h-8 sm:min-h-0 sm:w-auto"
              style={{ background: 'var(--accent-strong)' }}
            >
              {submitting ? (
                <Loader2 aria-hidden="true" className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play aria-hidden="true" className="h-3.5 w-3.5" />
              )}
              {submitting ? '送出中...' : '開始無損合併'}
            </button>
          </div>
        </form>

        {/* Step 4: Background Merge Job Queue */}
        <section
          className="space-y-2 border-t pt-4"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-xs font-semibold">
              <FileVideo aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--accent)' }} />
              近期手動合併佇列（{jobs.length}）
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
              目前尚無手動合併任務紀錄。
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
                const st = getMergeJobStatusStyle(job.status);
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
                          title={job.output_path}
                        >
                          {basename(job.output_path)}
                        </span>
                        <span
                          className="rounded px-1.5 py-0.5 text-[11px]"
                          style={{ background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }}
                        >
                          {job.source_paths.length} 段
                        </span>
                      </div>

                      <span
                        className="rounded px-1.5 py-0.5 text-[11px] font-semibold"
                        style={{ background: st.bg, color: st.color }}
                      >
                        {st.label}
                        {job.status === 'running' ? ` ${pct}%` : ''}
                      </span>
                    </div>

                    <div
                      className="font-mono-num truncate text-[11px]"
                      style={{ color: 'var(--text-muted)' }}
                      title={job.output_path}
                    >
                      影片：{job.output_path}
                    </div>

                    {job.output_xml_path && (
                      <div
                        className="font-mono-num truncate text-[11px]"
                        style={{ color: 'var(--text-secondary)' }}
                        title={job.output_xml_path}
                      >
                        彈幕：{job.output_xml_path}
                        {job.danmaku_counts
                          ? `（共 ${job.danmaku_counts.total} 條：彈幕 ${job.danmaku_counts.d}、SC ${job.danmaku_counts.sc}、禮物 ${job.danmaku_counts.gift}、艦長 ${job.danmaku_counts.guard}）`
                          : ''}
                      </div>
                    )}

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
