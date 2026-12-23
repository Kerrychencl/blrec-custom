import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft, Clock, FileSearch, FolderSearch, Loader2, Play, Scale } from 'lucide-react';
import { api } from '../api/client';
import { ComparisonResultCard, getEndReasonBadge } from '../components/inspector/ComparisonResultCard';
import { Modal } from '../components/Modal';
import { useToast } from '../context/ToastContext';
import { basename, formatBytes, formatDuration, formatTimestamp } from '../lib/format';
import type {
  InspectorAnomalyEvent,
  InspectorCompareResult,
  InspectorPairedSession,
  InspectorScanPairsResponse,
} from '../types/api';

const STORAGE_COMPARE_DIR = 'blrec_inspector_compare_dir';

const inputStyle = {
  background: 'var(--bg-subtle)',
  borderColor: 'var(--border-strong)',
  color: 'var(--text-primary)',
};

function stripQuotes(raw: string): string {
  const s = raw.trim();
  if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
    return s.slice(1, -1).trim();
  }
  return s;
}

function formatClock(ts: number): string {
  const d = new Date(ts * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function InspectorPage() {
  const { notify } = useToast();
  const [mode, setMode] = useState<'folder' | 'manual'>('folder');

  // Folder pairing state
  const [leftDir, setLeftDir] = useState(
    () => localStorage.getItem(STORAGE_COMPARE_DIR) || ''
  );
  const [rightDir, setRightDir] = useState('');
  const [deepVerify, setDeepVerify] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [scanData, setScanData] = useState<InspectorScanPairsResponse | null>(null);
  const [pairResults, setPairResults] = useState<Record<string, InspectorCompareResult>>({});
  const [comparingPairIds, setComparingPairIds] = useState<Set<string>>(new Set());
  const [batchRunning, setBatchRunning] = useState(false);
  const [recycledByPair, setRecycledByPair] = useState<
    Record<string, { left?: boolean; right?: boolean }>
  >({});

  // Manual 2-file compare state
  const [leftFile, setLeftFile] = useState('');
  const [rightFile, setRightFile] = useState('');
  const [manualLoading, setManualLoading] = useState(false);
  const [manualResult, setManualResult] = useState<InspectorCompareResult | null>(null);
  const [manualRecycled, setManualRecycled] = useState<{ left?: boolean; right?: boolean }>({});

  // Confirm recycle modal
  const [recycleConfirm, setRecycleConfirm] = useState<{
    scopeKey: string;
    side: 'left' | 'right';
    paths: string[];
    label: string;
  } | null>(null);
  const [recyclingKey, setRecyclingKey] = useState<string | null>(null);

  useEffect(() => {
    void api
      .getInspectorDefaults()
      .then((res) => {
        if (res.blrec_dir) setRightDir(res.blrec_dir);
      })
      .catch(() => {});
  }, []);

  const handleScanPairs = async () => {
    const lDir = stripQuotes(leftDir);
    const rDir = stripQuotes(rightDir);
    if (!lDir) {
      notify('請先填入對照資料夾（來源 A）路徑', 'warning');
      return;
    }
    localStorage.setItem(STORAGE_COMPARE_DIR, lDir);
    setLeftDir(lDir);
    setRightDir(rDir);
    setScanning(true);
    try {
      const res = await api.scanInspectorPairs({
        left_dir: lDir,
        right_dir: rDir || undefined,
      });
      setScanData(res);
      setPairResults({});
      setRecycledByPair({});
      if (res.total_pairs === 0) {
        notify('未找到可配對的同場錄播（請確認兩個資料夾路徑與開播時間）', 'warning');
      } else {
        notify(`已配對出 ${res.total_pairs} 場同場錄播`, 'success');
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : '掃描配對失敗', 'error');
    } finally {
      setScanning(false);
    }
  };

  const runPairCompare = async (pair: InspectorPairedSession) => {
    setComparingPairIds((prev) => new Set(prev).add(pair.pair_id));
    try {
      const res = await api.compareRecordings({
        left_paths: pair.left_paths,
        right_paths: pair.right_paths,
        left_label: '來源 A',
        right_label: 'blrec',
        deep_verify: deepVerify,
      });
      setPairResults((prev) => ({ ...prev, [pair.pair_id]: res }));
    } catch (err) {
      notify(err instanceof Error ? err.message : '驗片比對失敗', 'error');
    } finally {
      setComparingPairIds((prev) => {
        const next = new Set(prev);
        next.delete(pair.pair_id);
        return next;
      });
    }
  };

  const handleBatchCompare = async () => {
    if (!scanData || scanData.pairs.length === 0) return;
    setBatchRunning(true);
    try {
      const targets = scanData.pairs.filter((p) => !pairResults[p.pair_id]).slice(0, 10);
      for (const pair of targets) {
        await runPairCompare(pair);
      }
      notify(`已完成 ${targets.length} 場批次驗片`, 'success');
    } finally {
      setBatchRunning(false);
    }
  };

  const handleManualCompare = async () => {
    const l = stripQuotes(leftFile);
    const r = stripQuotes(rightFile);
    if (!l || !r) {
      notify('請填入兩支要對比的影片完整路徑', 'warning');
      return;
    }
    setLeftFile(l);
    setRightFile(r);
    setManualLoading(true);
    setManualRecycled({});
    try {
      const res = await api.compareRecordings({
        left_paths: [l],
        right_paths: [r],
        left_label: '影片 A',
        right_label: '影片 B',
        deep_verify: deepVerify,
      });
      setManualResult(res);
    } catch (err) {
      notify(err instanceof Error ? err.message : '雙檔驗片失敗', 'error');
    } finally {
      setManualLoading(false);
    }
  };

  const handleOpenMpv = async (params: {
    path: string;
    anomalies: InspectorAnomalyEvent[];
    start_sec?: number;
    duration_sec?: number;
  }) => {
    try {
      const res = await api.openInspectorMpvPreview(params);
      notify(res.message, 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : '啟動 MPV 失敗', 'error');
    }
  };

  const handleConfirmRecycle = async () => {
    if (!recycleConfirm) return;
    const { scopeKey, side, paths } = recycleConfirm;
    setRecyclingKey(`${scopeKey}:${side}`);
    try {
      const res = await api.recycleRecordings({ paths, include_sidecars: true });
      notify(res.message, 'success');
      if (scopeKey === 'manual') {
        setManualRecycled((prev) => ({ ...prev, [side]: true }));
      } else {
        setRecycledByPair((prev) => ({
          ...prev,
          [scopeKey]: { ...(prev[scopeKey] || {}), [side]: true },
        }));
      }
      setRecycleConfirm(null);
    } catch (err) {
      notify(err instanceof Error ? err.message : '移至資源回收桶失敗', 'error');
    } finally {
      setRecyclingKey(null);
    }
  };

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="mb-1">
            <Link
              to="/tasks"
              className="inline-flex items-center gap-1 text-xs no-underline hover:underline"
              style={{ color: 'var(--text-muted)' }}
            >
              <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" />
              返回盯台總覽
            </Link>
          </div>
          <h1 className="flex items-center gap-2 text-lg font-bold tracking-tight">
            <Scale aria-hidden="true" className="h-5 w-5" style={{ color: 'var(--accent)' }} />
            影片體檢與雙檔比對
          </h1>
          <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
            快速掃描封包時間軸與碼率；優先順序為「先比有無損毀 → 再比碼率高低 → 最後比總時長」。
          </p>
        </div>

        <div
          role="group"
          aria-label="驗片模式"
          className="flex w-full items-center gap-1 rounded-lg border p-1 sm:w-auto"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <button
            type="button"
            onClick={() => setMode('folder')}
            className="inline-flex h-8 min-h-[38px] flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-md px-3 text-xs font-medium whitespace-nowrap sm:min-h-0 sm:flex-none"
            style={{
              background: mode === 'folder' ? 'var(--accent-soft)' : 'transparent',
              color: mode === 'folder' ? 'var(--accent)' : 'var(--text-secondary)',
            }}
          >
            <FolderSearch aria-hidden="true" className="h-3.5 w-3.5" />
            資料夾自動配對
          </button>
          <button
            type="button"
            onClick={() => setMode('manual')}
            className="inline-flex h-8 min-h-[38px] flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-md px-3 text-xs font-medium whitespace-nowrap sm:min-h-0 sm:flex-none"
            style={{
              background: mode === 'manual' ? 'var(--accent-soft)' : 'transparent',
              color: mode === 'manual' ? 'var(--accent)' : 'var(--text-secondary)',
            }}
          >
            <FileSearch aria-hidden="true" className="h-3.5 w-3.5" />
            手動指定兩支檔
          </button>
        </div>
      </div>

      {/* Mode 1: Folder auto-pairing */}
      {mode === 'folder' && (
        <section
          className="space-y-4 rounded-xl border p-4"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <label htmlFor="insp-left-dir" className="mb-1 block text-xs font-medium">
                對照資料夾路徑（來源 A，例如其他錄播工具目錄）
              </label>
              <input
                id="insp-left-dir"
                type="text"
                placeholder="例如：D:\recordings"
                value={leftDir}
                onChange={(e) => setLeftDir(e.target.value)}
                className="w-full rounded-md border px-3 py-2 text-sm"
                style={inputStyle}
              />
            </div>
            <div>
              <label htmlFor="insp-right-dir" className="mb-1 block text-xs font-medium">
                本機錄播資料夾路徑（來源 B，預設為 blrec 輸出目錄）
              </label>
              <input
                id="insp-right-dir"
                type="text"
                placeholder="預設自動帶入目前錄播輸出目錄"
                value={rightDir}
                onChange={(e) => setRightDir(e.target.value)}
                className="w-full rounded-md border px-3 py-2 text-sm"
                style={inputStyle}
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={deepVerify}
                onChange={(e) => setDeepVerify(e.target.checked)}
              />
              <span style={{ color: 'var(--text-secondary)' }}>
                若抓到異常時間點，加做局部解碼複查（僅掃可疑處前後 10 秒）
              </span>
            </label>

            <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
              {scanData && scanData.pairs.length > 0 && (
                <button
                  type="button"
                  disabled={batchRunning}
                  onClick={() => void handleBatchCompare()}
                  className="inline-flex h-9 min-h-[40px] flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-lg border px-3 text-xs font-semibold transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:min-h-0 sm:flex-none"
                  style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
                >
                  {batchRunning ? (
                    <Loader2 aria-hidden="true" className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play aria-hidden="true" className="h-3.5 w-3.5" />
                  )}
                  {batchRunning ? '批次驗片中...' : '批次驗片（最多 10 場）'}
                </button>
              )}
              <button
                type="button"
                disabled={scanning}
                onClick={() => void handleScanPairs()}
                className="inline-flex h-9 min-h-[40px] flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-lg px-4 text-xs font-semibold text-white disabled:opacity-60 sm:min-h-0 sm:flex-none"
                style={{ background: 'var(--accent-strong)' }}
              >
                {scanning ? (
                  <Loader2 aria-hidden="true" className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <FolderSearch aria-hidden="true" className="h-3.5 w-3.5" />
                )}
                {scanning ? '掃描中...' : '掃描同場配對'}
              </button>
            </div>
          </div>

          {scanData && (
            <div className="space-y-3 border-t pt-3" style={{ borderColor: 'var(--border-subtle)' }}>
              <div className="flex flex-wrap gap-4 text-xs" style={{ color: 'var(--text-muted)' }}>
                <span>
                  成功配對：<strong style={{ color: 'var(--text-primary)' }}>{scanData.total_pairs}</strong> 場
                </span>
                <span>來源 A 未配對：{scanData.unpaired_left} 場</span>
                <span>來源 B 未配對：{scanData.unpaired_right} 場</span>
              </div>

              {scanData.pairs.length > 0 && (
                <div className="space-y-2.5">
                  {scanData.pairs.map((pair) => {
                    const busy = comparingPairIds.has(pair.pair_id);
                    const result = pairResults[pair.pair_id];
                    return (
                      <div
                        key={pair.pair_id}
                        className="space-y-2 rounded-lg border p-3"
                        style={{
                          background: 'var(--bg-canvas)',
                          borderColor: 'var(--border-subtle)',
                        }}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="min-w-0 flex-1 space-y-0.5">
                            <div className="flex flex-wrap items-center gap-2 text-sm font-semibold">
                              <span>{pair.streamer_hint || '未知主播'}</span>
                              {pair.room_id && (
                                <span
                                  className="font-mono-num rounded px-1.5 py-0.5 text-xs"
                                  style={{ background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }}
                                >
                                  #{pair.room_id}
                                </span>
                              )}
                              <span
                                className="font-mono-num text-xs font-normal"
                                style={{ color: 'var(--text-muted)' }}
                              >
                                {formatTimestamp(pair.start_ts)}（開錄時間差 {pair.start_diff_sec} 秒）
                              </span>
                            </div>
                            <div
                              className="flex flex-col gap-0.5 text-xs sm:flex-row sm:flex-wrap sm:gap-x-4"
                              style={{ color: 'var(--text-muted)' }}
                            >
                              <span className="block max-w-full min-w-0 break-all sm:truncate">
                                來源 A：{basename(pair.left_paths[0])}
                                {pair.left_paths.length > 1 ? ` 等 ${pair.left_paths.length} 段` : ''}（
                                {formatBytes(pair.left_size)}）
                              </span>
                              <span className="block max-w-full min-w-0 break-all sm:truncate">
                                blrec：{basename(pair.right_paths[0])}
                                {pair.right_paths.length > 1 ? ` 等 ${pair.right_paths.length} 段` : ''}（
                                {formatBytes(pair.right_size)}）
                              </span>
                            </div>
                            {pair.reference_broadcast && (() => {
                              const rb = pair.reference_broadcast;
                              const endBadge = getEndReasonBadge(rb.end_reason, rb.status);
                              const endLabel =
                                rb.end_reason === 'streamer_ended'
                                  ? '下播'
                                  : rb.end_reason === 'recorder_stopped'
                                    ? '停錄'
                                    : rb.end_reason === 'recorder_interrupted'
                                      ? '中斷'
                                      : '結束';
                              return (
                                <div
                                  className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-md border px-3 py-1.5"
                                  style={{
                                    background: 'var(--bg-subtle)',
                                    borderColor: 'var(--border-strong)',
                                  }}
                                >
                                  <span
                                    className="inline-flex items-center gap-1.5 text-xs font-semibold"
                                    style={{ color: 'var(--text-primary)' }}
                                  >
                                    <Clock aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--accent)' }} />
                                    <span>參考直播時長</span>
                                    <span className="font-mono-num text-sm font-bold" style={{ color: 'var(--accent)' }}>
                                      {rb.duration_sec != null ? formatDuration(rb.duration_sec) : '進行中'}
                                    </span>
                                  </span>

                                  <span
                                    className="rounded px-2 py-0.5 text-[11px] font-semibold"
                                    style={{ background: endBadge.bg, color: endBadge.color }}
                                  >
                                    {endBadge.label}
                                  </span>

                                  {rb.has_midstream_break && (
                                    <span
                                      className="rounded px-2 py-0.5 text-[11px] font-semibold"
                                      style={{ background: 'var(--warn-soft)', color: 'var(--warn)' }}
                                    >
                                      {rb.had_recorder_stop ? '中途曾停錄／重連' : '中途曾斷線／分段'}
                                    </span>
                                  )}

                                  <span
                                    className="font-mono-num w-full text-xs sm:w-auto"
                                    style={{ color: 'var(--text-secondary)' }}
                                  >
                                    {rb.start_source === 'official' ? '官方開播' : '開錄'}{' '}
                                    {formatClock(rb.start_ts)}
                                    {rb.end_ts != null ? ` → ${endLabel} ${formatClock(rb.end_ts)}` : ' → 直播中'}
                                  </span>
                                </div>
                              );
                            })()}
                          </div>

                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void runPairCompare(pair)}
                            className="inline-flex h-8 min-h-[40px] w-full shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-md border px-3 text-xs font-semibold transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:min-h-0 sm:w-auto"
                            style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
                          >
                            {busy ? (
                              <Loader2 aria-hidden="true" className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Scale aria-hidden="true" className="h-3.5 w-3.5" />
                            )}
                            {busy ? '掃描中...' : result ? '重新驗片' : '立即驗片'}
                          </button>
                        </div>

                        {result && (
                          <ComparisonResultCard
                            result={result}
                            referenceBroadcast={pair.reference_broadcast}
                            recycledSides={recycledByPair[pair.pair_id] || {}}
                            recyclingSide={
                              recyclingKey === `${pair.pair_id}:left`
                                ? 'left'
                                : recyclingKey === `${pair.pair_id}:right`
                                  ? 'right'
                                  : null
                            }
                            onRecycleSide={(side, paths, label) =>
                              setRecycleConfirm({ scopeKey: pair.pair_id, side, paths, label })
                            }
                            onOpenMpv={(params) => void handleOpenMpv(params)}
                          />
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {/* Mode 2: Manual 2-file compare */}
      {mode === 'manual' && (
        <section
          className="space-y-4 rounded-xl border p-4"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="space-y-3">
            <div>
              <label htmlFor="insp-left-file" className="mb-1 block text-xs font-medium">
                影片 A 完整路徑（支援直接貼上 Windows「複製為路徑」）
              </label>
              <input
                id="insp-left-file"
                type="text"
                placeholder="例如：D:\recordings\stream_a.flv"
                value={leftFile}
                onChange={(e) => setLeftFile(e.target.value)}
                className="w-full rounded-md border px-3 py-2 text-sm"
                style={inputStyle}
              />
            </div>

            <div>
              <label htmlFor="insp-right-file" className="mb-1 block text-xs font-medium">
                影片 B 完整路徑
              </label>
              <input
                id="insp-right-file"
                type="text"
                placeholder="例如：E:\blrec\stream_b.mp4"
                value={rightFile}
                onChange={(e) => setRightFile(e.target.value)}
                className="w-full rounded-md border px-3 py-2 text-sm"
                style={inputStyle}
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={deepVerify}
                onChange={(e) => setDeepVerify(e.target.checked)}
              />
              <span style={{ color: 'var(--text-secondary)' }}>
                若抓到異常時間點，加做局部解碼複查（僅掃可疑處前後 10 秒）
              </span>
            </label>

            <button
              type="button"
              disabled={manualLoading}
              onClick={() => void handleManualCompare()}
              className="inline-flex h-9 min-h-[40px] w-full cursor-pointer items-center justify-center gap-1.5 rounded-lg px-4 text-xs font-semibold text-white disabled:opacity-60 sm:min-h-0 sm:w-auto"
              style={{ background: 'var(--accent-strong)' }}
            >
              {manualLoading ? (
                <Loader2 aria-hidden="true" className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Scale aria-hidden="true" className="h-3.5 w-3.5" />
              )}
              {manualLoading ? '掃描比對中...' : '開始雙檔驗片'}
            </button>
          </div>

          {manualResult && (
            <ComparisonResultCard
              result={manualResult}
              recycledSides={manualRecycled}
              recyclingSide={
                recyclingKey === 'manual:left'
                  ? 'left'
                  : recyclingKey === 'manual:right'
                    ? 'right'
                    : null
              }
              onRecycleSide={(side, paths, label) =>
                setRecycleConfirm({ scopeKey: 'manual', side, paths, label })
              }
              onOpenMpv={(params) => void handleOpenMpv(params)}
            />
          )}
        </section>
      )}

      <Modal
        open={Boolean(recycleConfirm)}
        onClose={() => !recyclingKey && setRecycleConfirm(null)}
        title="確認移至資源回收桶"
      >
        {recycleConfirm && (
          <div className="space-y-4 text-sm">
            <p style={{ color: 'var(--text-secondary)' }}>
              確定要將 <strong>{recycleConfirm.label}</strong> 的以下檔案（含同場彈幕與封面附屬檔）移至 Windows 資源回收桶嗎？此操作不會永久刪除，隨時可從資源回收桶還原。
            </p>
            <ul
              className="max-h-36 space-y-1 overflow-y-auto rounded-md border p-2.5 text-xs font-mono-num"
              style={{
                background: 'var(--bg-canvas)',
                borderColor: 'var(--border-subtle)',
                color: 'var(--text-muted)',
              }}
            >
              {recycleConfirm.paths.map((p) => (
                <li key={p} className="break-all">
                  {p}
                </li>
              ))}
            </ul>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                disabled={Boolean(recyclingKey)}
                onClick={() => setRecycleConfirm(null)}
                className="h-9 cursor-pointer rounded-lg border px-4 text-xs font-medium"
                style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
              >
                取消
              </button>
              <button
                type="button"
                disabled={Boolean(recyclingKey)}
                onClick={() => void handleConfirmRecycle()}
                className="h-9 cursor-pointer rounded-lg px-4 text-xs font-semibold text-white disabled:opacity-60"
                style={{ background: 'var(--danger)' }}
              >
                {recyclingKey ? '移動中...' : '移至資源回收桶'}
              </button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
