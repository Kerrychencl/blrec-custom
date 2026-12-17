import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Scale } from 'lucide-react';
import { api } from '../api/client';
import { HistorySessionDetailPanel } from '../components/history/HistorySessionDetailPanel';
import { HistorySessionsTable } from '../components/history/HistorySessionsTable';
import { HistorySummaryCards } from '../components/history/HistorySummaryCards';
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
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold tracking-tight">錄製歷史</h1>
          <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
            檢視各場錄製摘要、過程體檢狀態與下載／寫入速率曲線
          </p>
        </div>
        <Link
          to="/inspector"
          className="inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium no-underline transition-colors hover:bg-[var(--bg-hover)]"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-strong)',
            color: 'var(--text-primary)',
          }}
        >
          <Scale aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--accent)' }} />
          影片體檢／雙檔比對
        </Link>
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
      />

      <HistorySessionsTable
        statusFilter={statusFilter}
        onStatusChange={handleStatusChange}
        roomFilter={roomFilter}
        onRoomChange={handleRoomChange}
        rooms={rooms}
        daysFilter={daysFilter}
        onDaysChange={handleDaysChange}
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
    </div>
  );
}
