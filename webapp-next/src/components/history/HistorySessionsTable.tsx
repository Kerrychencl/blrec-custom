import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ExternalLink,
  RefreshCw,
  RotateCcw,
} from 'lucide-react';
import { HistoryPagination } from './HistoryPagination';
import {
  formatBytes,
  formatDuration,
  formatQualityLabel,
  formatRate,
  formatTimestamp,
} from '../../lib/format';
import type {
  HistoryRoomOption,
  HistorySession,
  HistorySessionStatus,
  PostprocessFailedItem,
} from '../../types/api';
import {
  DAYS_OPTIONS,
  formatRmb,
  getPostprocessBadge,
  getSessionStatusBadge,
  STATUS_OPTIONS,
} from './historyHelpers';

function formatCompactAmount(yuan: number): string {
  if (!Number.isFinite(yuan) || yuan <= 0) return '0';
  if (yuan >= 10) {
    return Math.round(yuan).toLocaleString();
  }
  const rounded = Math.round(yuan * 10) / 10;
  return rounded.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 1 });
}

interface RevenueSegment {
  key: 'sc' | 'guard' | 'gift';
  label: string;
  amount: number;
  color: string;
}

function getSortedRevenueSegments(
  guard: number | null | undefined,
  sc: number | null | undefined,
  gift: number | null | undefined
): RevenueSegment[] {
  const raw: RevenueSegment[] = [
    { key: 'sc', label: 'SC', amount: Number(sc ?? 0), color: 'var(--accent)' },
    { key: 'guard', label: '艦', amount: Number(guard ?? 0), color: 'var(--live)' },
    { key: 'gift', label: '禮', amount: Number(gift ?? 0), color: 'var(--ok)' },
  ];
  return raw
    .filter((item) => Number.isFinite(item.amount) && item.amount > 0)
    .sort((a, b) => b.amount - a.amount);
}

function formatRevenueBreakdown(
  guard: number | null | undefined,
  sc: number | null | undefined,
  gift: number | null | undefined
): string {
  return `艦 ${formatRmb(guard ?? 0)} · SC ${formatRmb(sc ?? 0)} · 禮 ${formatRmb(gift ?? 0)}`;
}

interface HistorySessionsTableProps {
  statusFilter: '' | HistorySessionStatus;
  onStatusChange: (status: '' | HistorySessionStatus) => void;
  rooms: HistoryRoomOption[];
  onNavigateStreamer: (roomId: number) => void;
  daysFilter: number;
  onDaysChange: (days: number) => void;
  isAnyLoading: boolean;
  onRefreshAll: () => void;
  sessionsLoading: boolean;
  items: HistorySession[];
  selectedSessionId: number | null;
  onSelectSession: (sessionId: number) => void;
  failedByRoom: Map<number, PostprocessFailedItem[]>;
  retryingKeys: Set<string>;
  onRetryRoom: (roomId: number, roomFailed: PostprocessFailedItem[]) => void;
  total: number;
  page: number;
  totalPages: number;
  rangeStart: number;
  rangeEnd: number;
  onPageChange: (nextPage: number) => void;
}

export function HistorySessionsTable({
  statusFilter,
  onStatusChange,
  rooms,
  onNavigateStreamer,
  daysFilter,
  onDaysChange,
  isAnyLoading,
  onRefreshAll,
  sessionsLoading,
  items,
  selectedSessionId,
  onSelectSession,
  failedByRoom,
  retryingKeys,
  onRetryRoom,
  total,
  page,
  totalPages,
  rangeStart,
  rangeEnd,
  onPageChange,
}: HistorySessionsTableProps) {
  return (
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
                onClick={() => onStatusChange(opt.value)}
                className="h-7 min-h-[36px] cursor-pointer rounded px-2.5 text-xs font-medium transition-colors sm:min-h-0"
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

        {/* Streamer Jump + Days Range + Refresh */}
        <div className="flex w-full flex-wrap items-center gap-2 md:w-auto">
          {rooms.length > 0 && (
            <select
              aria-label="切換至主播專屬頁"
              value=""
              onChange={(e) => {
                const rid = Number(e.target.value);
                if (rid > 0) onNavigateStreamer(rid);
              }}
              className="h-10 w-full basis-full cursor-pointer rounded-md border px-2.5 text-xs sm:h-8 sm:w-auto sm:basis-auto"
              style={{
                background: 'var(--bg-elevated)',
                borderColor: 'var(--border-strong)',
                color: 'var(--text-primary)',
              }}
            >
              <option value="">切換至主播專屬頁...</option>
              {rooms.map((r) => (
                <option key={r.room_id} value={r.room_id}>
                  {r.user_name ? `${r.user_name} (#${r.room_id})` : `房間 #${r.room_id}`}
                </option>
              ))}
            </select>
          )}

          <div
            role="group"
            aria-label="清單時間範圍"
            className="flex flex-wrap items-center gap-0.5 rounded-md border p-0.5"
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
                  onClick={() => onDaysChange(opt.value)}
                  className="h-7 min-h-[36px] cursor-pointer rounded px-2.5 text-xs font-medium transition-colors sm:min-h-0"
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
            onClick={onRefreshAll}
            className="flex h-8 min-h-[36px] cursor-pointer items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-0"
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
          <>
            <div className="hidden md:block">
              <table className="data-table">
            <thead>
              <tr>
                <th>狀態</th>
                <th>房間／主播</th>
                <th>直播標題</th>
                <th>時間與時長</th>
                <th>總大小</th>
                <th>總流水</th>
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
                    onClick={() => onSelectSession(item.id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onSelectSession(item.id);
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
                      <div className="flex flex-col items-start gap-1">
                        <span
                          className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs font-semibold whitespace-nowrap"
                          style={{ background: st.bg, color: st.color }}
                        >
                          {st.interrupted && (
                            <AlertTriangle aria-hidden="true" className="h-3.5 w-3.5" />
                          )}
                          {st.label}
                        </span>
                        {item.health_summary && !st.interrupted && (
                          <span
                            className="max-w-[11rem] truncate rounded px-1.5 py-0.5 text-[11px] font-medium"
                            style={{
                              background:
                                item.health_status === 'error'
                                  ? 'var(--danger-soft)'
                                  : 'var(--warn-soft)',
                              color:
                                item.health_status === 'error'
                                  ? 'var(--danger)'
                                  : 'var(--warn)',
                            }}
                            title={item.health_summary}
                          >
                            {item.health_summary}
                          </span>
                        )}
                      </div>
                    </td>

                    <td data-label="房間／主播">
                      <div className="flex flex-col gap-0.5">
                        <Link
                          to={`/history/streamer/${item.room_id}`}
                          onClick={(e) => e.stopPropagation()}
                          className="w-fit text-sm font-medium no-underline hover:underline"
                          style={{ color: 'var(--text-primary)' }}
                          title="查看該主播專屬歷史頁"
                        >
                          {item.user_name || '未知主播'}
                        </Link>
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
                        <div className="flex flex-wrap items-center gap-1.5 text-xs" style={{ color: 'var(--text-muted)' }}>
                          {item.area_name && <span>{item.area_name}</span>}
                          {item.quality_number && (
                            <span
                              className="rounded px-1.5 py-0.5 text-[11px] font-medium"
                              style={
                                item.is_transcoded
                                  ? { background: 'var(--warn-soft)', color: 'var(--warn)' }
                                  : { background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }
                              }
                              title={item.is_transcoded ? 'Bilibili 二壓轉碼串流' : undefined}
                            >
                              {formatQualityLabel(item.quality_number, item.is_transcoded)}
                            </span>
                          )}
                          {(item.title_history?.length ?? 0) > 1 && (
                            <span
                              className="rounded px-1.5 py-0.5 text-[11px] font-medium"
                              style={{ background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }}
                              title={item.title_history!.map((t) => t.title).join(' → ')}
                            >
                              改過 {item.title_history!.length - 1} 次標題
                            </span>
                          )}
                        </div>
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
                          {item.status === 'danmaku_only' ? '—' : formatBytes(item.total_size)}
                        </div>
                        {item.status !== 'danmaku_only' && item.file_count > 0 && (
                          <div style={{ color: 'var(--text-muted)' }}>
                            {item.file_count} 個檔案
                          </div>
                        )}
                      </div>
                    </td>

                    <td data-label="總流水">
                      {item.total_revenue_yuan != null ? (
                        (() => {
                          const revenueSegments = getSortedRevenueSegments(
                            item.guard_revenue_yuan,
                            item.sc_revenue_yuan,
                            item.gift_revenue_yuan
                          );
                          const revenueSegTotal = revenueSegments.reduce(
                            (sum, seg) => sum + seg.amount,
                            0
                          );
                          return (
                            <div
                              className="font-mono-num min-w-[144px] max-w-[196px] text-xs"
                              title={formatRevenueBreakdown(
                                item.guard_revenue_yuan,
                                item.sc_revenue_yuan,
                                item.gift_revenue_yuan
                              )}
                            >
                              <div
                                className="text-sm font-semibold whitespace-nowrap"
                                style={{
                                  color:
                                    item.total_revenue_yuan > 0
                                      ? 'var(--text-primary)'
                                      : 'var(--text-muted)',
                                }}
                              >
                                {formatRmb(item.total_revenue_yuan)}
                              </div>
                              {revenueSegments.length > 0 && revenueSegTotal > 0 && (
                                <>
                                  <div
                                    aria-hidden="true"
                                    className="mt-1 flex h-[3px] w-full overflow-hidden rounded-full"
                                    style={{ background: 'var(--border-subtle)' }}
                                  >
                                    {revenueSegments.map((seg) => (
                                      <span
                                        key={seg.key}
                                        style={{
                                          width: `${Math.max(4, (seg.amount / revenueSegTotal) * 100)}%`,
                                          background: seg.color,
                                        }}
                                      />
                                    ))}
                                  </div>
                                  <div
                                    className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] whitespace-nowrap"
                                    style={{ color: 'var(--text-muted)' }}
                                  >
                                    {revenueSegments.map((seg) => (
                                      <span
                                        key={seg.key}
                                        className="inline-flex items-center gap-1"
                                      >
                                        <span
                                          aria-hidden="true"
                                          className="inline-block h-1.5 w-1.5 rounded-full"
                                          style={{ background: seg.color }}
                                        />
                                        <span>
                                          {seg.label} {formatCompactAmount(seg.amount)}
                                        </span>
                                      </span>
                                    ))}
                                  </div>
                                </>
                              )}
                            </div>
                          );
                        })()
                      ) : (
                        <span
                          className="font-mono-num text-xs"
                          style={{ color: 'var(--text-muted)' }}
                        >
                          —
                        </span>
                      )}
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
                                    void onRetryRoom(item.room_id, roomFailed);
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
            </div>

            <div className="divide-y md:hidden" style={{ borderColor: 'var(--border-subtle)' }}>
              {items.map((item) => {
                const st = getSessionStatusBadge(item);
                const pp = getPostprocessBadge(item.postprocess_status);
                const isSelected = selectedSessionId === item.id;
                const roomFailed =
                  item.postprocess_status === 'failed' ||
                  item.postprocess_status === 'partial_failed'
                    ? (failedByRoom.get(item.room_id) ?? [])
                    : [];
                const isRoomRetrying = retryingKeys.has(`room:${item.room_id}`);
                return (
                  <div
                    key={item.id}
                    role="button"
                    tabIndex={0}
                    onClick={() => onSelectSession(item.id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onSelectSession(item.id);
                      }
                    }}
                    className="cursor-pointer space-y-2.5 p-3 transition-colors"
                    style={{
                      background: isSelected ? 'var(--bg-hover)' : undefined,
                      borderColor: 'var(--border-subtle)',
                      boxShadow: st.interrupted ? 'inset 3px 0 0 var(--danger)' : undefined,
                    }}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                        <span
                          className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs font-semibold whitespace-nowrap"
                          style={{ background: st.bg, color: st.color }}
                        >
                          {st.interrupted && (
                            <AlertTriangle aria-hidden="true" className="h-3.5 w-3.5" />
                          )}
                          {st.label}
                        </span>
                        {item.health_summary && !st.interrupted && (
                          <span
                            className="max-w-full rounded px-1.5 py-0.5 text-[11px] font-medium break-words"
                            style={{
                              background:
                                item.health_status === 'error'
                                  ? 'var(--danger-soft)'
                                  : 'var(--warn-soft)',
                              color:
                                item.health_status === 'error'
                                  ? 'var(--danger)'
                                  : 'var(--warn)',
                            }}
                            title={item.health_summary}
                          >
                            {item.health_summary}
                          </span>
                        )}
                      </div>
                      <div className="font-mono-num shrink-0 text-right text-xs">
                        <div className="font-semibold" style={{ color: 'var(--text-primary)' }}>
                          {item.status === 'danmaku_only' ? '—' : formatBytes(item.total_size)}
                        </div>
                        {item.status !== 'danmaku_only' && item.file_count > 0 && (
                          <div style={{ color: 'var(--text-muted)' }}>
                            {item.file_count} 個檔案
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                      <Link
                        to={`/history/streamer/${item.room_id}`}
                        onClick={(e) => e.stopPropagation()}
                        className="text-sm font-semibold no-underline hover:underline"
                        style={{ color: 'var(--text-primary)' }}
                        title="查看該主播專屬歷史頁"
                      >
                        {item.user_name || '未知主播'}
                      </Link>
                      <span
                        className="font-mono-num text-xs"
                        style={{ color: 'var(--text-muted)' }}
                      >
                        #{item.room_id}
                      </span>
                      <Link
                        to={`/tasks/${item.room_id}`}
                        onClick={(e) => e.stopPropagation()}
                        className="inline-flex cursor-pointer items-center gap-0.5 text-xs no-underline hover:underline"
                        style={{ color: 'var(--text-secondary)' }}
                        title="前往房間詳情"
                      >
                        詳情
                        <ExternalLink aria-hidden="true" className="h-3 w-3" />
                      </Link>
                    </div>

                    <div className="space-y-1">
                      <div
                        className="line-clamp-2 text-sm break-words"
                        style={{ color: 'var(--text-primary)' }}
                        title={item.title}
                      >
                        {item.title || '（無標題）'}
                      </div>
                      <div
                        className="flex flex-wrap items-center gap-1.5 text-xs"
                        style={{ color: 'var(--text-muted)' }}
                      >
                        {item.area_name && <span>{item.area_name}</span>}
                        {item.quality_number && (
                          <span
                            className="rounded px-1.5 py-0.5 text-[11px] font-medium"
                            style={
                              item.is_transcoded
                                ? { background: 'var(--warn-soft)', color: 'var(--warn)' }
                                : { background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }
                            }
                            title={item.is_transcoded ? 'Bilibili 二壓轉碼串流' : undefined}
                          >
                            {formatQualityLabel(item.quality_number, item.is_transcoded)}
                          </span>
                        )}
                        {(item.title_history?.length ?? 0) > 1 && (
                          <span
                            className="rounded px-1.5 py-0.5 text-[11px] font-medium"
                            style={{ background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }}
                            title={item.title_history!.map((t) => t.title).join(' → ')}
                          >
                            改過 {item.title_history!.length - 1} 次標題
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="font-mono-num space-y-1 text-xs">
                      <div className="flex flex-wrap gap-x-3 gap-y-0.5">
                        <span style={{ color: 'var(--text-primary)' }}>
                          {formatTimestamp(item.started_at)}
                        </span>
                        <span style={{ color: 'var(--text-secondary)' }}>
                          時長 {formatDuration(item.duration_sec)}
                        </span>
                      </div>
                      {st.interrupted && (
                        <div style={{ color: 'var(--danger)' }}>
                          最後存活 {formatTimestamp(item.last_heartbeat_at)}
                        </div>
                      )}
                      <div className="flex flex-wrap gap-x-3 gap-y-0.5">
                        <span style={{ color: 'var(--text-primary)' }}>
                          下 {formatRate(item.avg_dl_rate)}
                          <span style={{ color: 'var(--text-muted)' }}>
                            {' '}
                            / 峰 {formatRate(item.peak_dl_rate)}
                          </span>
                        </span>
                        <span style={{ color: 'var(--text-secondary)' }}>
                          寫 {formatRate(item.avg_rec_rate)}
                          <span style={{ color: 'var(--text-muted)' }}>
                            {' '}
                            / 峰 {formatRate(item.peak_rec_rate)}
                          </span>
                        </span>
                      </div>
                      {(() => {
                        const revenueSegments = getSortedRevenueSegments(
                          item.guard_revenue_yuan,
                          item.sc_revenue_yuan,
                          item.gift_revenue_yuan
                        );
                        const revenueSegTotal = revenueSegments.reduce(
                          (sum, seg) => sum + seg.amount,
                          0
                        );
                        return (
                          <div
                            className="mt-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-2.5 py-1.5"
                            title={
                              item.total_revenue_yuan != null
                                ? formatRevenueBreakdown(
                                    item.guard_revenue_yuan,
                                    item.sc_revenue_yuan,
                                    item.gift_revenue_yuan
                                  )
                                : undefined
                            }
                          >
                            <div className="flex items-baseline justify-between gap-2">
                              <span
                                className="text-[11px] whitespace-nowrap"
                                style={{ color: 'var(--text-muted)' }}
                              >
                                總流水
                              </span>
                              <span
                                className="text-sm font-semibold whitespace-nowrap"
                                style={{
                                  color:
                                    item.total_revenue_yuan != null && item.total_revenue_yuan > 0
                                      ? 'var(--text-primary)'
                                      : 'var(--text-muted)',
                                }}
                              >
                                {formatRmb(item.total_revenue_yuan)}
                              </span>
                            </div>
                            {revenueSegments.length > 0 && revenueSegTotal > 0 && (
                              <>
                                <div
                                  aria-hidden="true"
                                  className="mt-1 flex h-[3px] w-full overflow-hidden rounded-full"
                                  style={{ background: 'var(--border-subtle)' }}
                                >
                                  {revenueSegments.map((seg) => (
                                    <span
                                      key={seg.key}
                                      style={{
                                        width: `${Math.max(4, (seg.amount / revenueSegTotal) * 100)}%`,
                                        background: seg.color,
                                      }}
                                    />
                                  ))}
                                </div>
                                <div
                                  className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] whitespace-nowrap"
                                  style={{ color: 'var(--text-muted)' }}
                                >
                                  {revenueSegments.map((seg) => (
                                    <span
                                      key={seg.key}
                                      className="inline-flex items-center gap-1"
                                    >
                                      <span
                                        aria-hidden="true"
                                        className="inline-block h-1.5 w-1.5 rounded-full"
                                        style={{ background: seg.color }}
                                      />
                                      <span>
                                        {seg.label} {formatCompactAmount(seg.amount)}
                                      </span>
                                    </span>
                                  ))}
                                </div>
                              </>
                            )}
                          </div>
                        );
                      })()}
                    </div>

                    <div className="space-y-1 text-xs">
                      <div className="flex flex-wrap items-center gap-2">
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
                              void onRetryRoom(item.room_id, roomFailed);
                            }}
                            onKeyDown={(e) => e.stopPropagation()}
                            className="inline-flex min-h-[36px] cursor-pointer items-center gap-1 rounded border px-2.5 text-xs font-medium whitespace-nowrap transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50"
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
                  </div>
                );
              })}
            </div>
          </>
        )}
      </div>

      {/* Pagination */}
      {total > 0 && (
        <HistoryPagination
          page={page}
          totalPages={totalPages}
          total={total}
          rangeStart={rangeStart}
          rangeEnd={rangeEnd}
          unitLabel="筆紀錄"
          loading={sessionsLoading}
          onPageChange={onPageChange}
        />
      )}
    </section>
  );
}
