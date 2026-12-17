import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FileVideo,
  RefreshCw,
  RotateCcw,
} from 'lucide-react';
import { api } from '../api/client';
import { RateTrendChart } from '../components/RateTrendChart';
import { useToast } from '../context/ToastContext';
import {
  basename,
  formatBytes,
  formatDuration,
  formatRate,
  formatTimestamp,
} from '../lib/format';
import type {
  HistoryMetricsResponse,
  HistoryPostprocessStatus,
  HistorySession,
  HistorySessionDetail,
  HistorySessionStatus,
  HistorySessionsResponse,
  PostprocessFailedItem,
} from '../types/api';

const PAGE_SIZE = 30;

const RANGE_OPTIONS: ReadonlyArray<{ label: string; hours: number }> = [
  { label: '1 小時', hours: 1 },
  { label: '6 小時', hours: 6 },
  { label: '24 小時', hours: 24 },
  { label: '7 天', hours: 168 },
  { label: '30 天', hours: 720 },
];

const STATUS_OPTIONS: ReadonlyArray<{ label: string; value: '' | HistorySessionStatus }> = [
  { label: '全部', value: '' },
  { label: '異常中斷', value: 'interrupted' },
  { label: '正常結束', value: 'finished' },
  { label: '手動停止', value: 'cancelled' },
  { label: '錄製中', value: 'recording' },
];

const DAYS_OPTIONS: ReadonlyArray<{ label: string; value: number }> = [
  { label: '近 7 天', value: 7 },
  { label: '近 30 天', value: 30 },
  { label: '全部', value: 0 },
];

function parseRoomParam(raw: string | null): number {
  if (!raw) return 0;
  const parsed = Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : 0;
}

function normalizePathKey(path: string): string {
  return path.replace(/\\/g, '/').trim().toLowerCase();
}

function getSessionStatusBadge(session: HistorySession): {
  label: string;
  bg: string;
  color: string;
  interrupted: boolean;
} {
  if (session.is_interrupted || session.status === 'interrupted') {
    return {
      label: '異常中斷',
      bg: 'var(--danger-soft)',
      color: 'var(--danger)',
      interrupted: true,
    };
  }
  switch (session.status) {
    case 'recording':
      return {
        label: '錄製中',
        bg: 'var(--live-soft)',
        color: 'var(--live)',
        interrupted: false,
      };
    case 'finished':
      return {
        label: '正常結束',
        bg: 'var(--ok-soft)',
        color: 'var(--ok)',
        interrupted: false,
      };
    case 'cancelled':
      return {
        label: '手動停止',
        bg: 'var(--bg-subtle)',
        color: 'var(--text-secondary)',
        interrupted: false,
      };
    default:
      return {
        label: session.status,
        bg: 'var(--bg-subtle)',
        color: 'var(--text-secondary)',
        interrupted: false,
      };
  }
}

function getPostprocessBadge(status: HistoryPostprocessStatus): {
  label: string;
  bg: string;
  color: string;
  isError: boolean;
} {
  switch (status) {
    case 'completed':
      return { label: '已完成', bg: 'var(--ok-soft)', color: 'var(--ok)', isError: false };
    case 'processing':
      return { label: '轉檔中', bg: 'var(--warn-soft)', color: 'var(--warn)', isError: false };
    case 'pending':
      return { label: '等待中', bg: 'var(--warn-soft)', color: 'var(--warn)', isError: false };
    case 'partial_failed':
      return { label: '部分失敗', bg: 'var(--danger-soft)', color: 'var(--danger)', isError: true };
    case 'failed':
      return { label: '轉檔失敗', bg: 'var(--danger-soft)', color: 'var(--danger)', isError: true };
    case 'skipped':
      return {
        label: '已略過',
        bg: 'var(--bg-subtle)',
        color: 'var(--text-secondary)',
        isError: false,
      };
    default:
      return {
        label: '無',
        bg: 'var(--bg-subtle)',
        color: 'var(--text-muted)',
        isError: false,
      };
  }
}

export function HistoryPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { notify } = useToast();

  const initialRoom = parseRoomParam(searchParams.get('room'));

  const [roomFilter, setRoomFilter] = useState<number>(initialRoom);
  const [statusFilter, setStatusFilter] = useState<'' | HistorySessionStatus>('');
  const [daysFilter, setDaysFilter] = useState<number>(30);
  const [page, setPage] = useState<number>(0);
  const [rangeHours, setRangeHours] = useState<number>(24);

  const [sessionsData, setSessionsData] = useState<HistorySessionsResponse | null>(null);
  const [sessionsLoading, setSessionsLoading] = useState<boolean>(true);

  const [metricsData, setMetricsData] = useState<HistoryMetricsResponse | null>(null);
  const [metricsLoading, setMetricsLoading] = useState<boolean>(true);

  const [selectedSessionId, setSelectedSessionId] = useState<number | null>(null);
  const [sessionDetail, setSessionDetail] = useState<HistorySessionDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);

  const [failedItems, setFailedItems] = useState<PostprocessFailedItem[]>([]);
  const [retryingKeys, setRetryingKeys] = useState<Set<string>>(() => new Set());

  // Sync URL ?room= changes (e.g., navigating from TaskDetailPage)
  useEffect(() => {
    const paramRoom = parseRoomParam(searchParams.get('room'));
    setRoomFilter((prev) => {
      if (prev !== paramRoom) {
        setPage(0);
        setSelectedSessionId(null);
        setSessionDetail(null);
        return paramRoom;
      }
      return prev;
    });
  }, [searchParams]);

  const loadSessions = useCallback(async () => {
    setSessionsLoading(true);
    try {
      const res = await api.getHistorySessions({
        room_id: roomFilter > 0 ? roomFilter : undefined,
        status: statusFilter || undefined,
        days: daysFilter > 0 ? daysFilter : undefined,
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
      });
      setSessionsData(res);
    } catch (err) {
      notify(err instanceof Error ? err.message : '載入錄製歷史失敗', 'error');
    } finally {
      setSessionsLoading(false);
    }
  }, [roomFilter, statusFilter, daysFilter, page, notify]);

  const loadMetrics = useCallback(async () => {
    setMetricsLoading(true);
    try {
      const res = await api.getHistoryMetrics({
        room_id: roomFilter,
        hours: rangeHours,
        max_points: 240,
      });
      setMetricsData(res);
    } catch (err) {
      notify(err instanceof Error ? err.message : '載入速率趨勢失敗', 'error');
    } finally {
      setMetricsLoading(false);
    }
  }, [roomFilter, rangeHours, notify]);

  const loadSessionDetail = useCallback(
    async (sessionId: number) => {
      setDetailLoading(true);
      try {
        const detail = await api.getHistorySessionDetail(sessionId, 240);
        setSessionDetail(detail);
      } catch (err) {
        notify(err instanceof Error ? err.message : '載入場次明細失敗', 'error');
      } finally {
        setDetailLoading(false);
      }
    },
    [notify]
  );

  const loadFailedPostprocess = useCallback(async () => {
    try {
      const res = await api.getFailedPostprocessTasks();
      setFailedItems(res);
    } catch {
      // ignore transient error
    }
  }, []);

  useEffect(() => {
    void loadFailedPostprocess();
  }, [loadFailedPostprocess]);

  useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  useEffect(() => {
    if (selectedSessionId == null) {
      void loadMetrics();
    }
  }, [selectedSessionId, loadMetrics]);

  useEffect(() => {
    if (selectedSessionId != null) {
      void loadSessionDetail(selectedSessionId);
    }
  }, [selectedSessionId, loadSessionDetail]);

  const handleRoomChange = (nextRoomId: number) => {
    setRoomFilter(nextRoomId);
    setPage(0);
    setSelectedSessionId(null);
    setSessionDetail(null);
    const next = new URLSearchParams(searchParams);
    if (nextRoomId > 0) {
      next.set('room', String(nextRoomId));
    } else {
      next.delete('room');
    }
    setSearchParams(next, { replace: true });
  };

  const handleStatusChange = (nextStatus: '' | HistorySessionStatus) => {
    setStatusFilter(nextStatus);
    setPage(0);
  };

  const handleDaysChange = (nextDays: number) => {
    setDaysFilter(nextDays);
    setPage(0);
  };

  const handleSelectSession = (sessionId: number) => {
    setSelectedSessionId(sessionId);
  };

  const handleBackToOverview = () => {
    setSelectedSessionId(null);
    setSessionDetail(null);
  };

  const handleRefreshAll = () => {
    void loadFailedPostprocess();
    void loadSessions();
    if (selectedSessionId != null) {
      void loadSessionDetail(selectedSessionId);
    } else {
      void loadMetrics();
    }
  };

  const { failedByFileKey, failedByRoom } = useMemo(() => {
    const byFile = new Map<string, PostprocessFailedItem>();
    const byRoom = new Map<number, PostprocessFailedItem[]>();
    for (const item of failedItems) {
      byFile.set(`${item.room_id}:${normalizePathKey(item.source_path)}`, item);
      const list = byRoom.get(item.room_id);
      if (list) list.push(item);
      else byRoom.set(item.room_id, [item]);
    }
    return { failedByFileKey: byFile, failedByRoom: byRoom };
  }, [failedItems]);

  const refreshAfterRetry = useCallback(async () => {
    await Promise.all([
      loadFailedPostprocess(),
      loadSessions(),
      selectedSessionId != null ? loadSessionDetail(selectedSessionId) : Promise.resolve(),
    ]);
  }, [loadFailedPostprocess, loadSessions, loadSessionDetail, selectedSessionId]);

  const handleRetryFile = async (matched: PostprocessFailedItem) => {
    const key = `file:${matched.id}`;
    setRetryingKeys((prev) => new Set(prev).add(key));
    try {
      await api.retryPostprocessTask(matched.id);
      notify(`已重新加入轉檔佇列：${basename(matched.source_path)}`, 'success');
      await refreshAfterRetry();
    } catch (err) {
      notify(err instanceof Error ? err.message : '重新轉檔失敗', 'error');
    } finally {
      setRetryingKeys((prev) => {
        const next = new Set(prev);
        next.delete(key);
        return next;
      });
    }
  };

  const handleRetryRoom = async (roomId: number, roomFailed: PostprocessFailedItem[]) => {
    if (roomFailed.length === 0) return;
    const key = `room:${roomId}`;
    setRetryingKeys((prev) => new Set(prev).add(key));
    try {
      if (roomFailed.length === 1) {
        await api.retryPostprocessTask(roomFailed[0].id);
        notify(`已重新加入轉檔佇列：${basename(roomFailed[0].source_path)}`, 'success');
      } else {
        const res = await api.retryAllFailedPostprocessTasks(roomId);
        const requeuedCount = res.data?.requeued?.length ?? 0;
        const skippedCount = res.data?.skipped?.length ?? 0;
        if (skippedCount > 0) {
          notify(
            `房間 #${roomId} 已重新入列 ${requeuedCount} 筆，略過 ${skippedCount} 筆`,
            requeuedCount > 0 ? 'warning' : 'error'
          );
        } else {
          notify(`房間 #${roomId} 已重新入列 ${requeuedCount} 筆轉檔任務`, 'success');
        }
      }
      await refreshAfterRetry();
    } catch (err) {
      notify(err instanceof Error ? err.message : '重新轉檔失敗', 'error');
    } finally {
      setRetryingKeys((prev) => {
        const next = new Set(prev);
        next.delete(key);
        return next;
      });
    }
  };

  const rooms = useMemo(() => {
    const list = sessionsData?.rooms ?? [];
    if (roomFilter > 0 && !list.some((r) => r.room_id === roomFilter)) {
      return [{ room_id: roomFilter, user_name: '' }, ...list];
    }
    return list;
  }, [sessionsData?.rooms, roomFilter]);

  const currentRoomLabel = useMemo(() => {
    if (roomFilter <= 0) return '全站總計';
    const found = rooms.find((r) => r.room_id === roomFilter);
    return found?.user_name ? `${found.user_name} (#${roomFilter})` : `房間 #${roomFilter}`;
  }, [roomFilter, rooms]);

  const summary = sessionsData?.summary ?? {
    total_sessions: 0,
    interrupted_count: 0,
    finished_count: 0,
    cancelled_count: 0,
    recording_count: 0,
    total_bytes: 0,
  };

  const items = sessionsData?.items ?? [];
  const total = sessionsData?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const rangeStart = total === 0 ? 0 : page * PAGE_SIZE + 1;
  const rangeEnd = Math.min(total, (page + 1) * PAGE_SIZE);

  // Active curve stats for the 4th summary card
  const activeStats = useMemo(() => {
    if (selectedSessionId != null && sessionDetail) {
      return {
        avgDl: sessionDetail.avg_dl_rate,
        peakDl: sessionDetail.peak_dl_rate,
        avgRec: sessionDetail.avg_rec_rate,
        peakRec: sessionDetail.peak_rec_rate,
      };
    }
    const st = metricsData?.stats;
    return {
      avgDl: st?.avg_dl_rate ?? 0,
      peakDl: st?.peak_dl_rate ?? 0,
      avgRec: st?.avg_rec_rate ?? 0,
      peakRec: st?.peak_rec_rate ?? 0,
    };
  }, [selectedSessionId, sessionDetail, metricsData]);

  const isSingleSessionMode = selectedSessionId != null;
  const isDetailInterrupted =
    sessionDetail != null &&
    (sessionDetail.is_interrupted || sessionDetail.status === 'interrupted');

  const isAnyLoading = sessionsLoading || (isSingleSessionMode ? detailLoading : metricsLoading);

  return (
    <div className="space-y-4">
      {/* Top 4 Summary Cards */}
      <section aria-label="錄製歷史摘要" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div
          className="rounded-lg border p-3.5"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-subtle)',
            boxShadow: 'var(--shadow-card)',
          }}
        >
          <div className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            總場次
          </div>
          <div
            className="font-mono-num mt-1 text-xl font-bold"
            style={{ color: 'var(--text-primary)' }}
          >
            {summary.total_sessions}
          </div>
          <div className="font-mono-num mt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
            正常結束 {summary.finished_count} · 手動停止 {summary.cancelled_count}
          </div>
        </div>

        <div
          className="rounded-lg border p-3.5"
          style={{
            background: 'var(--bg-surface)',
            borderColor: summary.interrupted_count > 0 ? 'var(--danger)' : 'var(--border-subtle)',
            boxShadow: 'var(--shadow-card)',
          }}
        >
          <div className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            異常中斷場次
          </div>
          <div
            className="font-mono-num mt-1 text-xl font-bold"
            style={{
              color: summary.interrupted_count > 0 ? 'var(--danger)' : 'var(--text-primary)',
            }}
          >
            {summary.interrupted_count}
          </div>
          <div className="font-mono-num mt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
            {summary.recording_count > 0
              ? `進行中 ${summary.recording_count} 場`
              : summary.interrupted_count > 0
                ? '請檢視中斷原因與曲線'
                : '篩選範圍內無異常中斷'}
          </div>
        </div>

        <div
          className="rounded-lg border p-3.5"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-subtle)',
            boxShadow: 'var(--shadow-card)',
          }}
        >
          <div className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            累計錄製容量
          </div>
          <div
            className="font-mono-num mt-1 text-xl font-bold"
            style={{ color: 'var(--text-primary)' }}
          >
            {formatBytes(summary.total_bytes)}
          </div>
          <div className="mt-1 truncate text-xs" style={{ color: 'var(--text-secondary)' }}>
            範圍：{currentRoomLabel}
          </div>
        </div>

        <div
          className="rounded-lg border p-3.5"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-subtle)',
            boxShadow: 'var(--shadow-card)',
          }}
        >
          <div className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            {isSingleSessionMode ? '單場速率（平均／峰值）' : '曲線速率（平均／峰值）'}
          </div>
          <div className="mt-1.5 space-y-1 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span style={{ color: 'var(--text-secondary)' }}>網路下載</span>
              <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
                {formatRate(activeStats.avgDl)} / {formatRate(activeStats.peakDl)}
              </span>
            </div>
            <div className="flex items-center justify-between gap-2">
              <span style={{ color: 'var(--text-secondary)' }}>硬碟寫入</span>
              <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
                {formatRate(activeStats.avgRec)} / {formatRate(activeStats.peakRec)}
              </span>
            </div>
          </div>
        </div>
      </section>

      {/* Rate Trend Chart Card */}
      <section
        aria-label="速率趨勢曲線"
        className="rounded-lg border p-4"
        style={{
          background: 'var(--bg-surface)',
          borderColor: 'var(--border-subtle)',
          boxShadow: 'var(--shadow-card)',
        }}
      >
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0 flex-1">
            {isSingleSessionMode ? (
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-base font-semibold" style={{ color: 'var(--text-primary)' }}>
                  單場速率趨勢
                </h2>
                {sessionDetail && (
                  <>
                    <span
                      className="font-mono-num rounded px-2 py-0.5 text-xs font-medium"
                      style={{
                        background: 'var(--bg-subtle)',
                        color: 'var(--text-secondary)',
                      }}
                    >
                      #{sessionDetail.room_id}
                    </span>
                    <span className="text-sm font-medium" style={{ color: 'var(--text-primary)' }}>
                      {sessionDetail.user_name || '未知主播'}
                    </span>
                    <span
                      className="truncate text-sm"
                      style={{ color: 'var(--text-secondary)' }}
                      title={sessionDetail.title}
                    >
                      {sessionDetail.title || '（無標題）'}
                    </span>
                  </>
                )}
              </div>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-base font-semibold" style={{ color: 'var(--text-primary)' }}>
                  速率趨勢曲線
                </h2>
                <span
                  className="rounded px-2 py-0.5 text-xs"
                  style={{
                    background: 'var(--bg-subtle)',
                    color: 'var(--text-secondary)',
                  }}
                >
                  {currentRoomLabel}
                </span>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {isSingleSessionMode ? (
              <button
                type="button"
                onClick={handleBackToOverview}
                className="flex h-8 cursor-pointer items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
                style={{
                  borderColor: 'var(--border-strong)',
                  color: 'var(--text-primary)',
                }}
              >
                <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" />
                返回區間總覽
              </button>
            ) : (
              <div
                role="group"
                aria-label="時間區間"
                className="flex flex-wrap items-center gap-1 rounded-md border p-0.5"
                style={{
                  borderColor: 'var(--border-subtle)',
                  background: 'var(--bg-canvas)',
                }}
              >
                {RANGE_OPTIONS.map((opt) => {
                  const active = rangeHours === opt.hours;
                  return (
                    <button
                      key={opt.hours}
                      type="button"
                      onClick={() => setRangeHours(opt.hours)}
                      className="h-7 cursor-pointer rounded px-2.5 text-xs font-medium transition-colors"
                      style={{
                        background: active ? 'var(--bg-hover)' : 'transparent',
                        color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                      }}
                    >
                      {opt.label}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        <RateTrendChart
          points={isSingleSessionMode ? (sessionDetail?.metrics ?? []) : (metricsData?.points ?? [])}
          loading={isSingleSessionMode ? detailLoading : metricsLoading}
          startTs={isSingleSessionMode ? sessionDetail?.started_at : metricsData?.start_ts}
          endTs={
            isSingleSessionMode
              ? (sessionDetail?.ended_at ?? sessionDetail?.last_heartbeat_at)
              : metricsData?.end_ts
          }
          interruptedAt={isDetailInterrupted ? sessionDetail?.last_heartbeat_at : null}
          emptyText={
            isSingleSessionMode
              ? '此場次無速率取樣資料。'
              : '此時間區間尚無速率取樣資料。'
          }
        />

        {/* Single-Session Detail Panel */}
        {isSingleSessionMode && sessionDetail && (
          <div
            className="mt-4 space-y-3 border-t pt-4"
            style={{ borderColor: 'var(--border-subtle)' }}
          >
            {isDetailInterrupted && (
              <div
                className="flex flex-wrap items-start gap-2.5 rounded-md border px-3 py-2.5 text-xs"
                style={{
                  background: 'var(--danger-soft)',
                  borderColor: 'var(--danger)',
                  color: 'var(--danger)',
                }}
              >
                <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" />
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="font-semibold">
                    異常中斷原因：{sessionDetail.interrupted_reason || '未記錄明確中斷原因'}
                  </div>
                  <div className="font-mono-num">
                    最後存活時間：{formatTimestamp(sessionDetail.last_heartbeat_at)}
                  </div>
                </div>
              </div>
            )}

            <div
              className="flex flex-wrap gap-x-5 gap-y-1.5 text-xs"
              style={{ color: 'var(--text-secondary)' }}
            >
              <span>
                開始時間：
                <strong className="font-mono-num" style={{ color: 'var(--text-primary)' }}>
                  {formatTimestamp(sessionDetail.started_at)}
                </strong>
              </span>
              <span>
                {isDetailInterrupted ? '最後存活：' : '結束時間：'}
                <strong className="font-mono-num" style={{ color: 'var(--text-primary)' }}>
                  {formatTimestamp(sessionDetail.ended_at ?? sessionDetail.last_heartbeat_at)}
                </strong>
              </span>
              <span>
                錄製時長：
                <strong className="font-mono-num" style={{ color: 'var(--text-primary)' }}>
                  {formatDuration(sessionDetail.duration_sec)}
                </strong>
              </span>
              <span>
                總大小：
                <strong className="font-mono-num" style={{ color: 'var(--text-primary)' }}>
                  {formatBytes(sessionDetail.total_size)}
                </strong>
              </span>
              {sessionDetail.area_name && (
                <span>
                  分區：
                  <strong style={{ color: 'var(--text-primary)' }}>
                    {sessionDetail.area_name}
                  </strong>
                </span>
              )}
            </div>

            {/* Session Files List */}
            <div>
              <div
                className="mb-2 flex items-center gap-1.5 text-xs font-semibold"
                style={{ color: 'var(--text-secondary)' }}
              >
                <FileVideo aria-hidden="true" className="h-3.5 w-3.5" />
                <span>錄製檔案明細（{sessionDetail.files.length}）</span>
              </div>

              {sessionDetail.files.length === 0 ? (
                <div
                  className="rounded-md border px-3 py-3 text-xs"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    background: 'var(--bg-canvas)',
                    color: 'var(--text-muted)',
                  }}
                >
                  此場次尚未記錄任何錄製檔案。
                </div>
              ) : (
                <div
                  className="divide-y rounded-md border"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    background: 'var(--bg-canvas)',
                  }}
                >
                  {sessionDetail.files.map((file) => {
                    const pp = getPostprocessBadge(file.postprocess_status);
                    const displayPath = file.result_path || file.source_path;
                    const matchedFailed =
                      file.postprocess_status === 'failed'
                        ? failedByFileKey.get(`${file.room_id}:${normalizePathKey(file.source_path)}`)
                        : undefined;
                    const isFileRetrying =
                      matchedFailed != null && retryingKeys.has(`file:${matchedFailed.id}`);
                    return (
                      <div
                        key={file.id}
                        className="flex flex-col gap-1 px-3 py-2 text-xs sm:flex-row sm:items-center sm:justify-between"
                        style={{ borderColor: 'var(--border-subtle)' }}
                      >
                        <div className="min-w-0 flex-1">
                          <div
                            className="font-mono-num truncate font-medium"
                            style={{ color: 'var(--text-primary)' }}
                            title={displayPath}
                          >
                            {basename(displayPath)}
                          </div>
                          {file.postprocess_error && (
                            <div
                              className="mt-0.5 break-words text-xs"
                              style={{ color: 'var(--danger)' }}
                            >
                              錯誤：{file.postprocess_error}
                            </div>
                          )}
                        </div>

                        <div className="flex shrink-0 items-center gap-3">
                          <span
                            className="font-mono-num"
                            style={{ color: 'var(--text-secondary)' }}
                          >
                            {formatBytes(file.file_size)}
                          </span>
                          <span
                            className="rounded px-2 py-0.5 text-xs font-medium"
                            style={{ background: pp.bg, color: pp.color }}
                          >
                            {pp.label}
                          </span>
                          {matchedFailed && (
                            <button
                              type="button"
                              disabled={isFileRetrying}
                              onClick={() => void handleRetryFile(matchedFailed)}
                              className="inline-flex h-6 cursor-pointer items-center gap-1 rounded border px-2 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50"
                              style={{
                                borderColor: 'var(--border-strong)',
                                color: 'var(--text-primary)',
                              }}
                            >
                              <RotateCcw
                                aria-hidden="true"
                                className={`h-3 w-3 ${isFileRetrying ? 'animate-spin' : ''}`}
                              />
                              {isFileRetrying ? '重試中...' : '重新轉檔'}
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        )}
      </section>

      {/* History Sessions List Card */}
      <section aria-label="歷史錄製紀錄" className="space-y-3">
        {/* Filter Toolbar */}
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-subtle)',
            boxShadow: 'var(--shadow-card)',
          }}
        >
          {/* Status Filter Buttons */}
          <div
            role="group"
            aria-label="狀態篩選"
            className="flex flex-wrap items-center gap-1 rounded-md border p-0.5"
            style={{
              borderColor: 'var(--border-subtle)',
              background: 'var(--bg-canvas)',
            }}
          >
            {STATUS_OPTIONS.map((opt) => {
              const active = statusFilter === opt.value;
              const isInterruptedBtn = opt.value === 'interrupted';
              return (
                <button
                  key={opt.value || 'all'}
                  type="button"
                  onClick={() => handleStatusChange(opt.value)}
                  className="h-7 cursor-pointer rounded px-2.5 text-xs font-medium transition-colors"
                  style={{
                    background: active
                      ? isInterruptedBtn
                        ? 'var(--danger-soft)'
                        : 'var(--bg-hover)'
                      : 'transparent',
                    color: active
                      ? isInterruptedBtn
                        ? 'var(--danger)'
                        : 'var(--text-primary)'
                      : 'var(--text-secondary)',
                  }}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>

          {/* Room Select + Days Range + Refresh */}
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="篩選房間"
              value={roomFilter}
              onChange={(e) => handleRoomChange(Number(e.target.value))}
              className="h-8 cursor-pointer rounded-md border px-2.5 text-xs"
              style={{
                background: 'var(--bg-elevated)',
                borderColor: 'var(--border-strong)',
                color: 'var(--text-primary)',
              }}
            >
              <option value={0}>全部房間</option>
              {rooms.map((r) => (
                <option key={r.room_id} value={r.room_id}>
                  {r.user_name ? `${r.user_name} (#${r.room_id})` : `房間 #${r.room_id}`}
                </option>
              ))}
            </select>

            <div
              role="group"
              aria-label="清單時間範圍"
              className="flex items-center gap-0.5 rounded-md border p-0.5"
              style={{
                borderColor: 'var(--border-subtle)',
                background: 'var(--bg-canvas)',
              }}
            >
              {DAYS_OPTIONS.map((opt) => {
                const active = daysFilter === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => handleDaysChange(opt.value)}
                    className="h-7 cursor-pointer rounded px-2.5 text-xs font-medium transition-colors"
                    style={{
                      background: active ? 'var(--bg-hover)' : 'transparent',
                      color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                    }}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>

            <button
              type="button"
              disabled={isAnyLoading}
              onClick={handleRefreshAll}
              className="flex h-8 cursor-pointer items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50"
              style={{
                borderColor: 'var(--border-strong)',
                color: 'var(--text-primary)',
              }}
            >
              <RefreshCw
                aria-hidden="true"
                className={`h-3.5 w-3.5 ${isAnyLoading ? 'animate-spin' : ''}`}
              />
              刷新
            </button>
          </div>
        </div>

        {/* Sessions Table */}
        <div className="table-wrapper scroller" style={{ boxShadow: 'var(--shadow-card)' }}>
          {sessionsLoading && items.length === 0 ? (
            <div
              className="py-12 text-center text-sm"
              style={{ color: 'var(--text-muted)' }}
            >
              正在載入錄製歷史紀錄...
            </div>
          ) : items.length === 0 ? (
            <div
              className="py-12 text-center text-sm"
              style={{ color: 'var(--text-muted)' }}
            >
              符合篩選條件的錄製紀錄為空。
            </div>
          ) : (
            <table className="data-table responsive-stack">
              <thead>
                <tr>
                  <th>狀態</th>
                  <th>房間／主播</th>
                  <th>直播標題</th>
                  <th>時間與時長</th>
                  <th>總大小</th>
                  <th>速率（下載／寫入）</th>
                  <th>轉檔結果</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => {
                  const st = getSessionStatusBadge(item);
                  const pp = getPostprocessBadge(item.postprocess_status);
                  const isSelected = selectedSessionId === item.id;
                  return (
                    <tr
                      key={item.id}
                      tabIndex={0}
                      onClick={() => handleSelectSession(item.id)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          handleSelectSession(item.id);
                        }
                      }}
                      className="cursor-pointer transition-colors"
                      style={{
                        background: isSelected ? 'var(--bg-hover)' : undefined,
                      }}
                    >
                      <td
                        data-label="狀態"
                        style={
                          st.interrupted
                            ? { boxShadow: 'inset 3px 0 0 var(--danger)' }
                            : undefined
                        }
                      >
                        <span
                          className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs font-semibold whitespace-nowrap"
                          style={{ background: st.bg, color: st.color }}
                        >
                          {st.interrupted && (
                            <AlertTriangle aria-hidden="true" className="h-3.5 w-3.5" />
                          )}
                          {st.label}
                        </span>
                      </td>

                      <td data-label="房間／主播">
                        <div className="flex flex-col gap-0.5">
                          <span
                            className="text-sm font-medium"
                            style={{ color: 'var(--text-primary)' }}
                          >
                            {item.user_name || '未知主播'}
                          </span>
                          <div className="flex items-center gap-1.5 text-xs">
                            <span
                              className="font-mono-num"
                              style={{ color: 'var(--text-muted)' }}
                            >
                              #{item.room_id}
                            </span>
                            <Link
                              to={`/tasks/${item.room_id}`}
                              onClick={(e) => e.stopPropagation()}
                              className="inline-flex cursor-pointer items-center gap-0.5 no-underline hover:underline"
                              style={{ color: 'var(--text-secondary)' }}
                              title="前往房間詳情"
                            >
                              詳情
                              <ExternalLink aria-hidden="true" className="h-3 w-3" />
                            </Link>
                          </div>
                        </div>
                      </td>

                      <td data-label="直播標題">
                        <div className="max-w-xs">
                          <div
                            className="truncate text-sm"
                            style={{ color: 'var(--text-primary)' }}
                            title={item.title}
                          >
                            {item.title || '（無標題）'}
                          </div>
                          {item.area_name && (
                            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                              {item.area_name}
                            </div>
                          )}
                        </div>
                      </td>

                      <td data-label="時間與時長">
                        <div className="font-mono-num space-y-0.5 text-xs">
                          <div style={{ color: 'var(--text-primary)' }}>
                            {formatTimestamp(item.started_at)}
                          </div>
                          <div style={{ color: 'var(--text-secondary)' }}>
                            時長 {formatDuration(item.duration_sec)}
                          </div>
                          {st.interrupted && (
                            <div style={{ color: 'var(--danger)' }}>
                              最後存活 {formatTimestamp(item.last_heartbeat_at)}
                            </div>
                          )}
                        </div>
                      </td>

                      <td data-label="總大小">
                        <div className="font-mono-num space-y-0.5 text-xs whitespace-nowrap">
                          <div
                            className="text-sm font-medium"
                            style={{ color: 'var(--text-primary)' }}
                          >
                            {formatBytes(item.total_size)}
                          </div>
                          {item.file_count > 0 && (
                            <div style={{ color: 'var(--text-muted)' }}>
                              {item.file_count} 個檔案
                            </div>
                          )}
                        </div>
                      </td>

                      <td data-label="速率（下載／寫入）">
                        <div className="font-mono-num space-y-0.5 text-xs whitespace-nowrap">
                          <div style={{ color: 'var(--text-primary)' }}>
                            下 {formatRate(item.avg_dl_rate)}
                            <span style={{ color: 'var(--text-muted)' }}>
                              {' '}
                              / 峰 {formatRate(item.peak_dl_rate)}
                            </span>
                          </div>
                          <div style={{ color: 'var(--text-secondary)' }}>
                            寫 {formatRate(item.avg_rec_rate)}
                            <span style={{ color: 'var(--text-muted)' }}>
                              {' '}
                              / 峰 {formatRate(item.peak_rec_rate)}
                            </span>
                          </div>
                        </div>
                      </td>

                      <td data-label="轉檔結果">
                        {(() => {
                          const roomFailed =
                            item.postprocess_status === 'failed' ||
                            item.postprocess_status === 'partial_failed'
                              ? (failedByRoom.get(item.room_id) ?? [])
                              : [];
                          const isRoomRetrying = retryingKeys.has(`room:${item.room_id}`);
                          return (
                            <div className="max-w-xs space-y-0.5 text-xs">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span
                                  className="inline-block rounded px-2 py-0.5 font-medium whitespace-nowrap"
                                  style={{ background: pp.bg, color: pp.color }}
                                >
                                  {pp.label}
                                </span>
                                {roomFailed.length > 0 && (
                                  <button
                                    type="button"
                                    disabled={isRoomRetrying}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      void handleRetryRoom(item.room_id, roomFailed);
                                    }}
                                    onKeyDown={(e) => e.stopPropagation()}
                                    className="inline-flex h-6 cursor-pointer items-center gap-1 rounded border px-2 text-xs font-medium whitespace-nowrap transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50"
                                    style={{
                                      borderColor: 'var(--border-strong)',
                                      color: 'var(--text-primary)',
                                    }}
                                  >
                                    <RotateCcw
                                      aria-hidden="true"
                                      className={`h-3 w-3 ${isRoomRetrying ? 'animate-spin' : ''}`}
                                    />
                                    {isRoomRetrying ? '重試中...' : '重新轉檔'}
                                  </button>
                                )}
                              </div>
                              {item.postprocess_summary && (
                                <div
                                  className="line-clamp-2 break-words"
                                  style={{
                                    color: pp.isError ? 'var(--danger)' : 'var(--text-secondary)',
                                  }}
                                  title={item.postprocess_summary}
                                >
                                  {item.postprocess_summary}
                                </div>
                              )}
                            </div>
                          );
                        })()}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        {/* Pagination */}
        {total > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-mono-num" style={{ color: 'var(--text-muted)' }}>
              顯示第 {rangeStart}–{rangeEnd} 筆，共 {total} 筆紀錄
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={page === 0 || sessionsLoading}
                onClick={() => setPage((p) => Math.max(0, p - 1))}
                className="flex h-8 cursor-pointer items-center gap-1 rounded-md border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-40"
                style={{
                  borderColor: 'var(--border-strong)',
                  color: 'var(--text-primary)',
                }}
              >
                <ChevronLeft aria-hidden="true" className="h-3.5 w-3.5" />
                上一頁
              </button>
              <span className="font-mono-num" style={{ color: 'var(--text-secondary)' }}>
                {page + 1} / {totalPages}
              </span>
              <button
                type="button"
                disabled={page + 1 >= totalPages || sessionsLoading}
                onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
                className="flex h-8 cursor-pointer items-center gap-1 rounded-md border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-40"
                style={{
                  borderColor: 'var(--border-strong)',
                  color: 'var(--text-primary)',
                }}
              >
                下一頁
                <ChevronRight aria-hidden="true" className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
