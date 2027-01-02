import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { FileVideo, Layers } from 'lucide-react';
import { api } from '../api/client';
import { HistorySessionDetailPanel } from '../components/history/HistorySessionDetailPanel';
import { HistorySessionsTable } from '../components/history/HistorySessionsTable';
import { HistorySummaryCards } from '../components/history/HistorySummaryCards';
import { ManualMergeModal } from '../components/history/ManualMergeModal';
import { ManualRemuxModal } from '../components/history/ManualRemuxModal';
import { useInlineRemux } from '../components/history/useInlineRemux';
import {
  normalizePathKey,
  PAGE_SIZE,
  parseRoomParam,
} from '../components/history/historyHelpers';
import { useToast } from '../context/ToastContext';
import { basename } from '../lib/format';
import type {
  HistoryMetricsResponse,
  HistorySessionDetail,
  HistorySessionStatus,
  HistorySessionsResponse,
  PostprocessFailedItem,
} from '../types/api';

const HISTORY_DAYS_OPTIONS: ReadonlyArray<{ label: string; value: number }> = [
  { label: '近 7 天', value: 7 },
  { label: '近 30 天', value: 30 },
  { label: '近 90 天', value: 90 },
  { label: '近 1 年', value: 365 },
  { label: '全部', value: 0 },
];

export function HistoryPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { notify } = useToast();

  const legacyRoomId = parseRoomParam(searchParams.get('room'));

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
  const [manualRemuxOpen, setManualRemuxOpen] = useState(false);
  const [manualMergeOpen, setManualMergeOpen] = useState(false);
  const [manualMergeInitialPaths, setManualMergeInitialPaths] = useState<string[] | undefined>(
    undefined
  );

  const sessionsReqSeqRef = useRef(0);
  const metricsReqSeqRef = useRef(0);
  const detailReqSeqRef = useRef(0);

  // Redirect legacy /history?room=<roomId> directly to the unified streamer history page
  useEffect(() => {
    if (legacyRoomId > 0) {
      navigate(`/history/streamer/${legacyRoomId}`, { replace: true });
    }
  }, [legacyRoomId, navigate]);

  const loadSessions = useCallback(async () => {
    if (legacyRoomId > 0) return;
    const seq = ++sessionsReqSeqRef.current;
    setSessionsLoading(true);
    try {
      const res = await api.getHistorySessions({
        status: statusFilter || undefined,
        days: daysFilter > 0 ? daysFilter : undefined,
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
      });
      if (seq !== sessionsReqSeqRef.current) return;
      setSessionsData(res);
    } catch (err) {
      if (seq !== sessionsReqSeqRef.current) return;
      notify(err instanceof Error ? err.message : '載入錄製歷史失敗', 'error');
    } finally {
      if (seq === sessionsReqSeqRef.current) {
        setSessionsLoading(false);
      }
    }
  }, [legacyRoomId, statusFilter, daysFilter, page, notify]);

  const loadMetrics = useCallback(async () => {
    if (legacyRoomId > 0) return;
    const seq = ++metricsReqSeqRef.current;
    setMetricsLoading(true);
    try {
      const res = await api.getHistoryMetrics({
        room_id: 0,
        hours: rangeHours,
        max_points: 240,
      });
      if (seq !== metricsReqSeqRef.current) return;
      setMetricsData(res);
    } catch (err) {
      if (seq !== metricsReqSeqRef.current) return;
      notify(err instanceof Error ? err.message : '載入速率趨勢失敗', 'error');
    } finally {
      if (seq === metricsReqSeqRef.current) {
        setMetricsLoading(false);
      }
    }
  }, [legacyRoomId, rangeHours, notify]);

  const loadSessionDetail = useCallback(
    async (sessionId: number) => {
      const seq = ++detailReqSeqRef.current;
      setDetailLoading(true);
      try {
        const detail = await api.getHistorySessionDetail(sessionId, 240);
        if (seq !== detailReqSeqRef.current) return;
        setSessionDetail(detail);
      } catch (err) {
        if (seq !== detailReqSeqRef.current) return;
        notify(err instanceof Error ? err.message : '載入場次明細失敗', 'error');
      } finally {
        if (seq === detailReqSeqRef.current) {
          setDetailLoading(false);
        }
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

  const handleNavigateStreamer = (nextRoomId: number) => {
    if (nextRoomId > 0) {
      navigate(`/history/streamer/${nextRoomId}`);
    }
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
    detailReqSeqRef.current += 1;
    setDetailLoading(false);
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

  const {
    activeJobsByPath: remuxActiveJobsByPath,
    submittingPaths: remuxSubmittingPaths,
    startRemuxFile,
  } = useInlineRemux(() => {
    void refreshAfterRetry();
  });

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
            `房間 #${roomId} 已重新入列 ${requeuedCount} 筆，略過 ${skippedCount} 筆（請確認房間錄製器已啟用）`,
            requeuedCount > 0 ? 'warning' : 'error'
          );
        } else {
          notify(`房間 #${roomId} 已重新入列 ${requeuedCount} 筆轉檔失敗任務`, 'success');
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

  const rooms = sessionsData?.rooms ?? [];
  const currentRoomLabel = '全站總計';

  const summary = sessionsData?.summary ?? {
    total_sessions: 0,
    interrupted_count: 0,
    finished_count: 0,
    cancelled_count: 0,
    recording_count: 0,
    danmaku_only_count: 0,
    total_bytes: 0,
    total_revenue_yuan: 0,
    gift_revenue_yuan: 0,
    sc_revenue_yuan: 0,
    guard_revenue_yuan: 0,
    revenue_session_count: 0,
  };

  const items = sessionsData?.items ?? [];
  const total = sessionsData?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const rangeStart = total === 0 ? 0 : page * PAGE_SIZE + 1;
  const rangeEnd = Math.min(total, (page + 1) * PAGE_SIZE);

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

  if (legacyRoomId > 0) {
    return null;
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold tracking-tight">全站錄製歷史</h1>
          <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
            檢視全站錄製摘要、過程體檢狀態與下載／寫入速率曲線，點擊主播名稱可進入專屬歷史頁
          </p>
        </div>

        <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
          <button
            type="button"
            onClick={() => setManualRemuxOpen(true)}
            className="inline-flex min-h-[36px] cursor-pointer items-center justify-center gap-1.5 rounded-md border px-3 text-xs font-semibold transition-colors hover:bg-[var(--bg-hover)] sm:h-8 sm:min-h-0"
            style={{
              borderColor: 'var(--border-strong)',
              background: 'var(--bg-surface)',
              color: 'var(--text-primary)',
            }}
          >
            <FileVideo aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--accent)' }} />
            手動轉封裝 MP4
          </button>

          <button
            type="button"
            onClick={() => {
              setManualMergeInitialPaths(undefined);
              setManualMergeOpen(true);
            }}
            className="inline-flex min-h-[36px] cursor-pointer items-center justify-center gap-1.5 rounded-md border px-3 text-xs font-semibold transition-colors hover:bg-[var(--bg-hover)] sm:h-8 sm:min-h-0"
            style={{
              borderColor: 'var(--border-strong)',
              background: 'var(--bg-surface)',
              color: 'var(--text-primary)',
            }}
          >
            <Layers aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--accent)' }} />
            手動合併分段
          </button>

          <div
            role="group"
            aria-label="時間範圍篩選"
            className="flex w-full flex-wrap items-center justify-between gap-0.5 rounded-md border p-0.5 sm:w-auto sm:justify-start"
            style={{
              borderColor: 'var(--border-subtle)',
              background: 'var(--bg-surface)',
            }}
          >
            {HISTORY_DAYS_OPTIONS.map((opt) => {
              const active = daysFilter === opt.value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => handleDaysChange(opt.value)}
                  className="min-h-[36px] flex-1 cursor-pointer whitespace-nowrap rounded px-2 text-xs font-medium transition-colors sm:h-7 sm:min-h-0 sm:flex-none sm:px-2.5"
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
        </div>
      </div>

      <HistorySummaryCards
        summary={summary}
        currentRoomLabel={currentRoomLabel}
        isSingleSessionMode={isSingleSessionMode}
        activeStats={activeStats}
      />

      <HistorySessionDetailPanel
        isSingleSessionMode={isSingleSessionMode}
        currentRoomLabel={currentRoomLabel}
        rangeHours={rangeHours}
        onRangeHoursChange={setRangeHours}
        onBackToOverview={handleBackToOverview}
        sessionDetail={sessionDetail}
        detailLoading={detailLoading}
        metricsData={metricsData}
        metricsLoading={metricsLoading}
        isDetailInterrupted={isDetailInterrupted}
        failedByFileKey={failedByFileKey}
        retryingKeys={retryingKeys}
        onRetryFile={(matched) => void handleRetryFile(matched)}
        remuxActiveJobsByPath={remuxActiveJobsByPath}
        remuxSubmittingPaths={remuxSubmittingPaths}
        onRemuxFile={(path) => void startRemuxFile(path)}
        onMergeSessionFiles={(paths) => {
          setManualMergeInitialPaths(paths);
          setManualMergeOpen(true);
        }}
      />

      <HistorySessionsTable
        statusFilter={statusFilter}
        onStatusChange={handleStatusChange}
        rooms={rooms}
        onNavigateStreamer={handleNavigateStreamer}
        isAnyLoading={isAnyLoading}
        onRefreshAll={handleRefreshAll}
        sessionsLoading={sessionsLoading}
        items={items}
        selectedSessionId={selectedSessionId}
        onSelectSession={handleSelectSession}
        failedByRoom={failedByRoom}
        retryingKeys={retryingKeys}
        onRetryRoom={(roomId, roomFailed) => void handleRetryRoom(roomId, roomFailed)}
        total={total}
        page={page}
        totalPages={totalPages}
        rangeStart={rangeStart}
        rangeEnd={rangeEnd}
        onPageChange={setPage}
      />

      <ManualRemuxModal
        open={manualRemuxOpen}
        onClose={() => setManualRemuxOpen(false)}
        onJobCompleted={() => void refreshAfterRetry()}
      />

      <ManualMergeModal
        open={manualMergeOpen}
        onClose={() => setManualMergeOpen(false)}
        initialPaths={manualMergeInitialPaths}
        onJobCompleted={() => void refreshAfterRetry()}
      />
    </div>
  );
}
