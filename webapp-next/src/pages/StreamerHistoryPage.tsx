import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  ArrowLeft,
  Coins,
  ExternalLink,
  FileVideo,
  Layers,
  ListVideo,
  RefreshCw,
  ScrollText,
  UserSearch,
} from 'lucide-react';
import { api } from '../api/client';
import { BiliImage } from '../components/BiliImage';
import {
  formatRmb,
  getActiveGuardTiers,
  getGuardMultiMonthBadge,
  getSortedRevenueSegments,
  normalizePathKey,
} from '../components/history/historyHelpers';
import { ManualMergeModal } from '../components/history/ManualMergeModal';
import { ManualRemuxModal } from '../components/history/ManualRemuxModal';
import { StreamerAudiencePanel } from '../components/history/StreamerAudiencePanel';
import { StreamerCalendarHeatmap } from '../components/history/StreamerCalendarHeatmap';
import { StreamerSessionsList } from '../components/history/StreamerSessionsList';
import { useLiveMonitor } from '../context/LiveMonitorContext';
import { useToast } from '../context/ToastContext';
import { basename, formatBytes, formatLiveStatus, formatTimestamp } from '../lib/format';
import type {
  HistoryRoomOption,
  OfflineRevenueEvent,
  PostprocessFailedItem,
  StreamerHistoryResponse,
} from '../types/api';

const STREAMER_PAGE_SIZE = 10;

const TIME_RANGE_OPTIONS: ReadonlyArray<{ label: string; days: number | undefined }> = [
  { label: '近 7 天', days: 7 },
  { label: '近 30 天', days: 30 },
  { label: '近 90 天', days: 90 },
  { label: '近 1 年', days: 365 },
  { label: '全部', days: undefined },
];

function formatHoursMinutes(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds <= 0) {
    return '0 小時 0 分';
  }
  const totalMinutes = Math.round(seconds / 60);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  return `${hours.toLocaleString()} 小時 ${minutes} 分`;
}

export function StreamerHistoryPage() {
  const { roomId: rawRoomId } = useParams<{ roomId: string }>();
  const navigate = useNavigate();
  const { tasks } = useLiveMonitor();
  const { notify } = useToast();

  const roomId = useMemo(() => {
    const parsed = Number(rawRoomId);
    return Number.isInteger(parsed) && parsed > 0 ? parsed : 0;
  }, [rawRoomId]);

  const liveTask = useMemo(
    () => tasks.find((t) => t.room_info.room_id === roomId) ?? null,
    [tasks, roomId]
  );

  const [daysFilter, setDaysFilter] = useState<number | undefined>(30);
  const [page, setPage] = useState(0);
  const [activeTab, setActiveTab] = useState<'sessions' | 'audience' | 'offline'>('sessions');
  const [data, setData] = useState<StreamerHistoryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [historyRooms, setHistoryRooms] = useState<HistoryRoomOption[]>([]);
  const [failedItems, setFailedItems] = useState<PostprocessFailedItem[]>([]);
  const [retryingKeys, setRetryingKeys] = useState<Set<string>>(() => new Set());
  const [manualRemuxOpen, setManualRemuxOpen] = useState(false);
  const [manualMergeOpen, setManualMergeOpen] = useState(false);
  const [manualMergeInitialPaths, setManualMergeInitialPaths] = useState<string[] | undefined>(
    undefined
  );

  // Reset pagination when roomId changes
  useEffect(() => {
    setPage(0);
    setActiveTab('sessions');
  }, [roomId]);

  // Load known history rooms once for the unified streamer switcher dropdown
  useEffect(() => {
    let cancelled = false;
    api
      .getHistorySessions({ limit: 1 })
      .then((res) => {
        if (!cancelled) setHistoryRooms(res.rooms ?? []);
      })
      .catch(() => {
        // ignore transient error; live tasks fallback still works
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const loadFailedPostprocess = useCallback(async () => {
    if (roomId <= 0) return;
    try {
      const res = await api.getFailedPostprocessTasks(roomId);
      setFailedItems(res);
    } catch {
      // ignore transient error
    }
  }, [roomId]);

  const loadStreamerHistory = useCallback(async () => {
    if (roomId <= 0) {
      setLoading(false);
      setError('無效的房間編號');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await api.getStreamerHistory(roomId, {
        days: daysFilter,
        limit: STREAMER_PAGE_SIZE,
        offset: page * STREAMER_PAGE_SIZE,
        include_danmaku_stats: true,
      });
      setData(res);
    } catch (err) {
      const msg = err instanceof Error ? err.message : '載入主播歷史紀錄失敗';
      setError(msg);
      notify(msg, 'error');
    } finally {
      setLoading(false);
    }
  }, [roomId, daysFilter, page, notify]);

  useEffect(() => {
    void loadStreamerHistory();
  }, [loadStreamerHistory]);

  useEffect(() => {
    void loadFailedPostprocess();
  }, [loadFailedPostprocess]);

  const failedByFileKey = useMemo(() => {
    const map = new Map<string, PostprocessFailedItem>();
    for (const item of failedItems) {
      map.set(`${item.room_id}:${normalizePathKey(item.source_path)}`, item);
    }
    return map;
  }, [failedItems]);

  const handleRetryFile = useCallback(
    async (matched: PostprocessFailedItem) => {
      const key = `file:${matched.id}`;
      setRetryingKeys((prev) => new Set(prev).add(key));
      try {
        await api.retryPostprocessTask(matched.id);
        notify(`已重新加入轉檔佇列：${basename(matched.source_path)}`, 'success');
        await Promise.all([loadFailedPostprocess(), loadStreamerHistory()]);
      } catch (err) {
        notify(err instanceof Error ? err.message : '重新轉檔失敗', 'error');
      } finally {
        setRetryingKeys((prev) => {
          const next = new Set(prev);
          next.delete(key);
          return next;
        });
      }
    },
    [loadFailedPostprocess, loadStreamerHistory, notify]
  );

  const switcherOptions = useMemo(() => {
    const map = new Map<number, string>();
    for (const t of tasks) {
      map.set(t.room_info.room_id, t.user_info.name || '');
    }
    for (const r of historyRooms) {
      if (!map.has(r.room_id) || (!map.get(r.room_id) && r.user_name)) {
        map.set(r.room_id, r.user_name || '');
      }
    }
    if (roomId > 0) {
      const currentName = data?.user_name || map.get(roomId) || '';
      map.set(roomId, currentName);
    }
    return Array.from(map.entries()).map(([id, name]) => ({
      room_id: id,
      user_name: name,
    }));
  }, [tasks, historyRooms, roomId, data?.user_name]);

  const handleDaysChange = (nextDays: number | undefined) => {
    setDaysFilter(nextDays);
    setPage(0);
  };

  const handleRefreshAll = () => {
    void loadStreamerHistory();
    void loadFailedPostprocess();
  };

  if (roomId <= 0) {
    return (
      <div
        className="rounded-lg border p-8 text-center"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <p className="text-sm font-medium" style={{ color: 'var(--text-primary)' }}>
          無效的主播房間編號
        </p>
        <div className="mt-4 flex items-center justify-center gap-3 text-xs">
          <Link to="/tasks" className="underline" style={{ color: 'var(--accent-strong)' }}>
            返回盯台總覽
          </Link>
          <Link to="/history" className="underline" style={{ color: 'var(--text-secondary)' }}>
            前往全站歷史
          </Link>
        </div>
      </div>
    );
  }

  const displayName =
    data?.user_name || liveTask?.user_info.name || `房間 #${roomId}`;
  const displayFace = data?.face || liveTask?.user_info.face || '';
  const displayParentArea =
    data?.parent_area_name || liveTask?.room_info.parent_area_name || '';
  const displayArea = data?.area_name || liveTask?.room_info.area_name || '';
  const areaLabel =
    displayParentArea && displayArea && displayParentArea !== displayArea
      ? `${displayParentArea} / ${displayArea}`
      : displayArea || displayParentArea;
  const liveStatus = data?.live_status ?? liveTask?.room_info.live_status ?? 0;
  const isLive = liveStatus === 1;
  const isRound = liveStatus === 2;

  const summary = data?.summary ?? {
    total_sessions: 0,
    finished_count: 0,
    interrupted_count: 0,
    cancelled_count: 0,
    recording_count: 0,
    danmaku_only_count: 0,
    total_duration_sec: 0,
    total_bytes: 0,
    total_danmu: 0,
    avg_interacting_users: null,
    total_unique_interacting_users: null,
    sessions_with_danmaku_xml: 0,
    active_days_365: 0,
    total_revenue_yuan: 0,
    gift_revenue_yuan: 0,
    sc_revenue_yuan: 0,
    guard_revenue_yuan: 0,
    revenue_session_count: 0,
  };
  const offlineEvents: OfflineRevenueEvent[] = data?.offline_revenue_events ?? [];
  const offlineEventCount = summary.offline_event_count ?? offlineEvents.length;
  const revenueSessionCount = summary.revenue_session_count ?? 0;
  const hasRevenueData =
    (revenueSessionCount > 0 || offlineEventCount > 0) &&
    summary.total_revenue_yuan != null;

  return (
    <div className="space-y-4">
      {/* Breadcrumb & Unified History Hub Navigation */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Link
            to="/tasks"
            className="inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 font-medium no-underline transition-colors hover:bg-[var(--bg-hover)]"
            style={{
              background: 'var(--bg-surface)',
              borderColor: 'var(--border-strong)',
              color: 'var(--text-primary)',
            }}
          >
            <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" />
            返回盯台總覽
          </Link>

          <nav aria-label="麵包屑導覽" className="hidden items-center gap-1.5 sm:flex">
            <Link
              to="/history"
              className="no-underline hover:underline"
              style={{ color: 'var(--text-secondary)' }}
            >
              錄製歷史
            </Link>
            <span style={{ color: 'var(--text-muted)' }}>/</span>
            <span className="font-semibold" style={{ color: 'var(--text-primary)' }}>
              {displayName}{' '}
              <span className="font-mono-num font-normal" style={{ color: 'var(--text-muted)' }}>
                (#{roomId})
              </span>
            </span>
          </nav>
        </div>

        {/* Streamer Switcher + Time Range Filter + Refresh */}
        <div className="flex w-full flex-wrap items-center gap-2 md:w-auto">
          <select
            aria-label="切換主播歷史頁"
            value={roomId}
            onChange={(e) => {
              const nextId = Number(e.target.value);
              if (nextId === 0) {
                navigate('/history');
              } else if (nextId > 0 && nextId !== roomId) {
                navigate(`/history/streamer/${nextId}`);
              }
            }}
            className="min-h-[36px] min-w-0 max-w-full flex-1 cursor-pointer rounded-md border px-2.5 text-xs sm:h-8 sm:min-h-0 sm:max-w-[260px] sm:flex-none"
            style={{
              background: 'var(--bg-elevated)',
              borderColor: 'var(--border-strong)',
              color: 'var(--text-primary)',
            }}
          >
            <option value={0}>全站總覽</option>
            {switcherOptions.map((opt) => (
              <option key={opt.room_id} value={opt.room_id}>
                {opt.user_name ? `${opt.user_name} (#${opt.room_id})` : `房間 #${opt.room_id}`}
              </option>
            ))}
          </select>

          <div
            role="group"
            aria-label="時間範圍篩選"
            className="flex w-full flex-wrap items-center justify-between gap-0.5 rounded-md border p-0.5 sm:w-auto sm:justify-start"
            style={{
              borderColor: 'var(--border-subtle)',
              background: 'var(--bg-surface)',
            }}
          >
            {TIME_RANGE_OPTIONS.map((opt) => {
              const active = daysFilter === opt.days;
              return (
                <button
                  key={opt.label}
                  type="button"
                  onClick={() => handleDaysChange(opt.days)}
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

          <button
            type="button"
            onClick={() => setManualRemuxOpen(true)}
            className="inline-flex min-h-[36px] items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] sm:h-8 sm:min-h-0"
            style={{
              background: 'var(--bg-surface)',
              borderColor: 'var(--border-strong)',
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
            className="inline-flex min-h-[36px] items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] sm:h-8 sm:min-h-0"
            style={{
              background: 'var(--bg-surface)',
              borderColor: 'var(--border-strong)',
              color: 'var(--text-primary)',
            }}
          >
            <Layers aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--accent)' }} />
            手動合併分段
          </button>

          <button
            type="button"
            disabled={loading}
            onClick={handleRefreshAll}
            className="inline-flex min-h-[36px] items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:h-8 sm:min-h-0"
            style={{
              background: 'var(--bg-surface)',
              borderColor: 'var(--border-strong)',
              color: 'var(--text-primary)',
            }}
          >
            <RefreshCw
              aria-hidden="true"
              className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`}
            />
            刷新
          </button>
        </div>
      </div>

      {/* Level 1: Streamer Identity Header */}
      <section
        aria-label="主播基本資訊"
        className="rounded-lg border p-4"
        style={{
          background: 'var(--bg-surface)',
          borderColor: 'var(--border-subtle)',
          boxShadow: 'var(--shadow-card)',
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex min-w-0 items-center gap-3.5">
            <BiliImage
              key={displayFace}
              src={displayFace}
              alt={`${displayName} 頭像`}
              kind="avatar"
              className="h-14 w-14 shrink-0 rounded-full object-cover"
            />
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h1
                  className="truncate text-lg font-bold tracking-tight"
                  style={{ color: 'var(--text-primary)' }}
                >
                  {displayName}
                </h1>
                <span
                  className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-semibold"
                  style={{
                    background: isLive
                      ? 'var(--live-soft)'
                      : isRound
                        ? 'var(--warn-soft)'
                        : 'var(--bg-subtle)',
                    color: isLive
                      ? 'var(--live)'
                      : isRound
                        ? 'var(--warn)'
                        : 'var(--text-muted)',
                  }}
                >
                  {isLive && (
                    <span
                      className="h-1.5 w-1.5 rounded-full"
                      style={{ background: 'var(--live)' }}
                    />
                  )}
                  {formatLiveStatus(liveStatus)}
                </span>
              </div>

              <div
                className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs"
                style={{ color: 'var(--text-muted)' }}
              >
                <span className="font-mono-num">#{roomId}</span>
                {data?.uid ? <span className="font-mono-num">UID {data.uid}</span> : null}
                {areaLabel && <span>{areaLabel}</span>}
              </div>
            </div>
          </div>

          <div className="flex w-full flex-wrap items-center gap-2 text-xs sm:w-auto">
            <Link
              to={`/tasks/${roomId}`}
              className="inline-flex min-h-[36px] flex-1 items-center justify-center rounded-md border px-3 font-medium no-underline transition-colors hover:bg-[var(--bg-hover)] sm:h-8 sm:min-h-0 sm:flex-none"
              style={{
                borderColor: 'var(--border-strong)',
                color: 'var(--text-primary)',
              }}
            >
              房間詳情
            </Link>
            <Link
              to={`/logs?q=${roomId}`}
              className="inline-flex min-h-[36px] flex-1 items-center justify-center gap-1 rounded-md border px-3 font-medium no-underline transition-colors hover:bg-[var(--bg-hover)] sm:h-8 sm:min-h-0 sm:flex-none"
              style={{
                borderColor: 'var(--border-strong)',
                color: 'var(--text-primary)',
              }}
            >
              <ScrollText aria-hidden="true" className="h-3.5 w-3.5" />
              查看日誌
            </Link>
            <a
              href={`https://live.bilibili.com/${roomId}`}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-h-[36px] flex-1 items-center justify-center gap-1 rounded-md border px-3 font-medium no-underline transition-colors hover:bg-[var(--bg-hover)] sm:h-8 sm:min-h-0 sm:flex-none"
              style={{
                borderColor: 'var(--border-subtle)',
                color: 'var(--text-secondary)',
              }}
            >
              Bilibili 直播間
              <ExternalLink aria-hidden="true" className="h-3.5 w-3.5" />
            </a>
          </div>
        </div>
      </section>

      {error && (
        <div
          className="rounded-md border px-3.5 py-2.5 text-xs"
          style={{
            background: 'var(--danger-soft)',
            borderColor: 'var(--danger)',
            color: 'var(--danger)',
          }}
        >
          {error}
        </div>
      )}

      {/* 5 KPI Cards */}
      <section
        aria-label="主播歷史核心指標"
        className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5"
      >
        {/* KPI 1: 錄製場次 */}
        <div
          className="min-w-0 rounded-lg border p-3.5"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-subtle)',
            boxShadow: 'var(--shadow-card)',
          }}
        >
          <div className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            錄製場次
          </div>
          <div
            className="font-mono-num mt-1 text-lg font-bold sm:text-xl"
            style={{ color: 'var(--text-primary)' }}
          >
            {summary.total_sessions.toLocaleString()}
          </div>
          <div className="font-mono-num mt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
            正常結束 {summary.finished_count} · 異常中斷{' '}
            <span style={{ color: summary.interrupted_count > 0 ? 'var(--danger)' : undefined }}>
              {summary.interrupted_count}
            </span>
            {summary.cancelled_count > 0 ? ` · 手動停止 ${summary.cancelled_count}` : ''}
            {(summary.danmaku_only_count ?? 0) > 0 ? ` · 跳過錄製 ${summary.danmaku_only_count}` : ''}
          </div>
        </div>

        {/* KPI 2: 累計錄製時長 */}
        <div
          className="min-w-0 rounded-lg border p-3.5"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-subtle)',
            boxShadow: 'var(--shadow-card)',
          }}
        >
          <div className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            累計錄製時長
          </div>
          <div
            className="font-mono-num mt-1 text-lg font-bold sm:text-xl"
            style={{ color: 'var(--text-primary)' }}
          >
            {formatHoursMinutes(summary.total_duration_sec)}
          </div>
          <div className="font-mono-num mt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
            近 1 年活躍錄製 {summary.active_days_365} 天
          </div>
        </div>

        {/* KPI 3: 單場平均互動人數 */}
        <div
          className="min-w-0 rounded-lg border p-3.5"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-subtle)',
            boxShadow: 'var(--shadow-card)',
          }}
        >
          <div className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            單場平均互動人數
          </div>
          <div
            className="font-mono-num mt-1 text-lg font-bold sm:text-xl"
            style={{ color: 'var(--text-primary)' }}
          >
            {summary.avg_interacting_users != null
              ? `${summary.avg_interacting_users.toLocaleString()} 人`
              : '—'}
          </div>
          <div className="font-mono-num mt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
            {summary.total_unique_interacting_users != null
              ? `${summary.total_unique_interacting_users.toLocaleString()} 不重複觀眾`
              : '尚無彈幕互動統計'}{' '}
            / {summary.sessions_with_danmaku_xml} 場含彈幕檔
          </div>
        </div>

        {/* KPI 4: 累計錄影大小 */}
        <div
          className="min-w-0 rounded-lg border p-3.5"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-subtle)',
            boxShadow: 'var(--shadow-card)',
          }}
        >
          <div className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            累計錄影大小
          </div>
          <div
            className="font-mono-num mt-1 text-lg font-bold sm:text-xl"
            style={{ color: 'var(--text-primary)' }}
          >
            {formatBytes(summary.total_bytes)}
          </div>
          <div className="font-mono-num mt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
            {summary.total_danmu.toLocaleString()} 條彈幕
          </div>
        </div>

        {/* KPI 5: 區間預估總流水 */}
        <div
          className="col-span-2 min-w-0 rounded-lg border p-3.5 md:col-span-1"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-subtle)',
            boxShadow: 'var(--shadow-card)',
          }}
        >
          <div className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            區間預估總流水
          </div>
          <div
            className="font-mono-num mt-1 text-lg font-bold sm:text-xl"
            style={{
              color: hasRevenueData ? 'var(--text-primary)' : 'var(--text-muted)',
            }}
          >
            {hasRevenueData ? formatRmb(summary.total_revenue_yuan) : '—'}
          </div>
          <div
            className="font-mono-num mt-1 text-xs leading-relaxed"
            style={{ color: 'var(--text-secondary)' }}
          >
            {hasRevenueData ? (
              (() => {
                const activeGuardTiers = getActiveGuardTiers(summary);
                const guardMultiMonth = getGuardMultiMonthBadge(summary);
                const revenueSegments = getSortedRevenueSegments(
                  summary.guard_revenue_yuan,
                  summary.sc_revenue_yuan,
                  summary.gift_revenue_yuan,
                  '上艦'
                );
                const revenueSegmentTotal = revenueSegments.reduce(
                  (acc, seg) => acc + seg.amount,
                  0
                );
                return (
                  <>
                    <div
                      className="mt-1.5 flex h-[4px] w-full overflow-hidden rounded-full"
                      style={{ background: 'var(--bg-hover)' }}
                    >
                      {revenueSegmentTotal > 0 &&
                        revenueSegments.map((seg) => (
                          <div
                            key={seg.key}
                            style={{
                              width: `${(seg.amount / revenueSegmentTotal) * 100}%`,
                              background: seg.color,
                            }}
                            title={`${seg.label} ${formatRmb(seg.amount)}`}
                          />
                        ))}
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5">
                      <span className="inline-flex items-center gap-1 whitespace-nowrap">
                        <span
                          className="inline-block h-1.5 w-1.5 rounded-full"
                          style={{ background: 'var(--ok)' }}
                        />
                        禮 {formatRmb(summary.gift_revenue_yuan ?? 0)}
                      </span>
                      <span className="inline-flex items-center gap-1 whitespace-nowrap">
                        <span
                          className="inline-block h-1.5 w-1.5 rounded-full"
                          style={{ background: 'var(--accent)' }}
                        />
                        SC {formatRmb(summary.sc_revenue_yuan ?? 0)}
                      </span>
                    </div>
                    {activeGuardTiers.length > 0 ? (
                      <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                        <span
                          className="inline-block h-1.5 w-1.5 shrink-0 rounded-full"
                          style={{ background: 'var(--live)' }}
                        />
                        {activeGuardTiers.map((t, idx) => (
                          <span key={t.key} className="inline-flex items-center whitespace-nowrap">
                            {idx > 0 && <span className="mr-1">·</span>}
                            <span title={t.tooltip}>
                              {t.label} {formatRmb(t.revenue)}
                            </span>
                          </span>
                        ))}
                      </div>
                    ) : (summary.guard_revenue_yuan ?? 0) > 0 ? (
                      <div
                        className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5"
                        title={
                          guardMultiMonth
                            ? `${guardMultiMonth.label} · ${guardMultiMonth.tooltip}`
                            : undefined
                        }
                      >
                        <span
                          className="inline-block h-1.5 w-1.5 shrink-0 rounded-full"
                          style={{ background: 'var(--live)' }}
                        />
                        <span>上艦 {formatRmb(summary.guard_revenue_yuan ?? 0)}</span>
                      </div>
                    ) : null}
                    <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      計入 {revenueSessionCount.toLocaleString()} 場
                      {offlineEventCount > 0 && (
                        <>
                          {' · '}含未開播流水 {formatRmb(summary.offline_revenue_yuan ?? 0)}（
                          {offlineEventCount.toLocaleString()} 筆）
                        </>
                      )}
                    </div>
                  </>
                );
              })()
            ) : (
              <span style={{ color: 'var(--text-muted)' }}>區間內尚無流水統計</span>
            )}
          </div>
        </div>
      </section>

      {/* Level 2: 52-Week Recording Calendar Heatmap (Hover tooltip ONLY) */}
      <StreamerCalendarHeatmap
        calendar={data?.calendar ?? []}
        activeDays365={summary.active_days_365}
      />

      {/* Level 2b + Level 3: Primary Sessions Tab, Audience Lookup Tab & Offline Revenue Tab */}
      <section
        aria-label="錄播場次、觀眾反查與離線流水"
        className="rounded-lg border p-4"
        style={{
          background: 'var(--bg-surface)',
          borderColor: 'var(--border-subtle)',
          boxShadow: 'var(--shadow-card)',
        }}
      >
        <div
          role="tablist"
          aria-label="主播歷史分頁"
          className="no-scrollbar mb-4 flex items-center gap-1 overflow-x-auto border-b"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'sessions'}
            onClick={() => setActiveTab('sessions')}
            className="-mb-px inline-flex min-h-[40px] shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3.5 py-2 text-sm font-semibold transition-colors sm:min-h-0"
            style={{
              borderBottomColor: activeTab === 'sessions' ? 'var(--accent-strong)' : 'transparent',
              color: activeTab === 'sessions' ? 'var(--text-primary)' : 'var(--text-secondary)',
            }}
          >
            <ListVideo aria-hidden="true" className="h-4 w-4" />
            錄播場次
            <span
              className="font-mono-num rounded-full px-1.5 py-0.5 text-[11px]"
              style={{ background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }}
            >
              {data?.total ?? summary.total_sessions}
            </span>
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'audience'}
            onClick={() => setActiveTab('audience')}
            className="-mb-px inline-flex min-h-[40px] shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3.5 py-2 text-sm font-semibold transition-colors sm:min-h-0"
            style={{
              borderBottomColor: activeTab === 'audience' ? 'var(--accent-strong)' : 'transparent',
              color: activeTab === 'audience' ? 'var(--text-primary)' : 'var(--text-secondary)',
            }}
          >
            <UserSearch aria-hidden="true" className="h-4 w-4" />
            觀眾反查
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'offline'}
            onClick={() => setActiveTab('offline')}
            className="-mb-px inline-flex min-h-[40px] shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3.5 py-2 text-sm font-semibold transition-colors sm:min-h-0"
            style={{
              borderBottomColor: activeTab === 'offline' ? 'var(--accent-strong)' : 'transparent',
              color: activeTab === 'offline' ? 'var(--text-primary)' : 'var(--text-secondary)',
            }}
          >
            <Coins aria-hidden="true" className="h-4 w-4" />
            離線流水
            {offlineEventCount > 0 && (
              <span
                className="font-mono-num rounded-full px-1.5 py-0.5 text-[11px]"
                style={{ background: 'var(--info-soft)', color: 'var(--info)' }}
              >
                {offlineEventCount.toLocaleString()}
              </span>
            )}
          </button>
        </div>

        {activeTab === 'sessions' ? (
          <StreamerSessionsList
            key={roomId}
            sessions={data?.sessions ?? []}
            total={data?.total ?? 0}
            page={page}
            pageSize={STREAMER_PAGE_SIZE}
            loading={loading}
            onPageChange={setPage}
            failedByFileKey={failedByFileKey}
            retryingKeys={retryingKeys}
            onRetryFile={handleRetryFile}
            onMergeSessionFiles={(paths) => {
              setManualMergeInitialPaths(paths);
              setManualMergeOpen(true);
            }}
          />
        ) : activeTab === 'audience' ? (
          <StreamerAudiencePanel key={roomId} roomId={roomId} streamerName={displayName} />
        ) : (
          <div className="space-y-3">
            {offlineEvents.length === 0 ? (
              <div
                className="rounded-lg border px-4 py-8 text-center text-xs leading-relaxed"
                style={{
                  background: 'var(--bg-subtle)',
                  borderColor: 'var(--border-subtle)',
                  color: 'var(--text-muted)',
                }}
              >
                <p className="m-0 font-medium" style={{ color: 'var(--text-secondary)' }}>
                  此時間區間內無未開播離線流水紀錄
                </p>
                <p className="mt-1 mb-0">
                  主播未開播期間（含開播前暖場或下播後）若監控連線收到上艦、SC 或付費禮物，將自動記錄於此並納入上方總流水統計。
                </p>
              </div>
            ) : (
              <div
                className="overflow-hidden rounded-lg border"
                style={{ borderColor: 'var(--border-subtle)' }}
              >
                <ul
                  className="m-0 divide-y p-0 list-none"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  {offlineEvents.map((ev) => {
                    const badge =
                      ev.kind === 'guard'
                        ? ev.guard_level === 1
                          ? { label: '總督', bg: 'var(--danger-soft)', color: 'var(--danger)' }
                          : ev.guard_level === 2
                            ? { label: '提督', bg: 'var(--warn-soft)', color: 'var(--warn)' }
                            : { label: '艦長', bg: 'var(--live-soft)', color: 'var(--live)' }
                        : ev.kind === 'sc'
                          ? { label: 'SC', bg: 'var(--info-soft)', color: 'var(--info)' }
                          : { label: '禮物', bg: 'var(--bg-subtle)', color: 'var(--text-secondary)' };

                    const detailParts: string[] = [];
                    if (ev.title) detailParts.push(ev.title);
                    if (ev.kind === 'guard' && ev.guard_months > 0) {
                      detailParts.push(`${ev.guard_months} 個月`);
                    }
                    if (ev.kind !== 'guard' && ev.count > 1) {
                      detailParts.push(`× ${ev.count}`);
                    }

                    return (
                      <li
                        key={ev.id}
                        className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-xs"
                        style={{ borderColor: 'var(--border-subtle)' }}
                      >
                        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2.5 gap-y-1">
                          <span
                            className="font-mono-num shrink-0"
                            style={{ color: 'var(--text-muted)' }}
                          >
                            {formatTimestamp(ev.event_ts)}
                          </span>
                          <span
                            className="shrink-0 rounded px-1.5 py-0.5 text-[11px] font-semibold"
                            style={{ background: badge.bg, color: badge.color }}
                          >
                            {badge.label}
                          </span>
                          <span className="font-semibold" style={{ color: 'var(--text-primary)' }}>
                            {ev.sender_name || '匿名'}
                          </span>
                          {ev.uid && (
                            <a
                              href={`https://space.bilibili.com/${ev.uid}`}
                              target="_blank"
                              rel="noreferrer"
                              className="font-mono-num inline-flex items-center gap-0.5 no-underline hover:underline"
                              style={{ color: 'var(--accent)' }}
                              title="前往 Bilibili 個人空間"
                            >
                              ({ev.uid})
                              <ExternalLink aria-hidden="true" className="h-3 w-3" />
                            </a>
                          )}
                          {detailParts.length > 0 && (
                            <span
                              className="min-w-0 break-words"
                              style={{ color: 'var(--text-secondary)' }}
                            >
                              {detailParts.join(' · ')}
                            </span>
                          )}
                        </div>
                        <span
                          className="font-mono-num shrink-0 font-semibold"
                          style={{ color: 'var(--text-primary)' }}
                        >
                          {formatRmb(ev.revenue_yuan)}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
          </div>
        )}
      </section>

      <ManualRemuxModal
        open={manualRemuxOpen}
        onClose={() => setManualRemuxOpen(false)}
        onJobCompleted={handleRefreshAll}
      />

      <ManualMergeModal
        open={manualMergeOpen}
        onClose={() => setManualMergeOpen(false)}
        initialPaths={manualMergeInitialPaths}
        onJobCompleted={handleRefreshAll}
      />
    </div>
  );
}
