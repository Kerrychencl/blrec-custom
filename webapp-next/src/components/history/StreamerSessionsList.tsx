import { useCallback, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ChevronDown,
  FileImage,
  FileText,
  FileVideo,
  Layers,
  Loader2,
  MessageSquareText,
  RotateCcw,
  Search,
  Users,
} from 'lucide-react';
import { HistoryPagination } from './HistoryPagination';
import { api } from '../../api/client';
import { RateTrendChart } from '../RateTrendChart';
import {
  basename,
  formatBytes,
  formatDuration,
  formatQualityLabel,
  formatRate,
  formatStreamFormat,
  formatTimestamp,
} from '../../lib/format';
import type {
  HistorySessionDetail,
  HistorySessionStatus,
  PostprocessFailedItem,
  StreamerHistorySession,
} from '../../types/api';
import {
  formatGuardCountDetail,
  formatGuardCountSummary,
  formatRevenueBreakdown,
  formatRmb,
  getActiveGuardTiers,
  getGuardMultiMonthBadge,
  getPostprocessBadge,
  getSessionStatusBadge,
  getSortedRevenueSegments,
  normalizePathKey,
  STATUS_OPTIONS,
  type GuardTierFields,
} from './historyHelpers';
import { GuardRevenueItems } from './GuardRevenueItems';
import { RemuxFileButton } from './RemuxFileButton';
import { useInlineRemux } from './useInlineRemux';

interface StreamerSessionsListProps {
  sessions: StreamerHistorySession[];
  total: number;
  page: number;
  pageSize: number;
  loading: boolean;
  onPageChange: (nextPage: number) => void;
  failedByFileKey: Map<string, PostprocessFailedItem>;
  retryingKeys: Set<string>;
  onRetryFile: (matched: PostprocessFailedItem) => Promise<void>;
  onMergeSessionFiles?: (paths: string[]) => void;
}

function formatShortDateTime(epochSeconds: number): string {
  if (!epochSeconds || epochSeconds <= 0) return '—';
  const d = new Date(epochSeconds * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function formatWallTime(epochSeconds: number): string {
  if (!epochSeconds || epochSeconds <= 0) return '—';
  const d = new Date(epochSeconds * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

const SESSION_ROW_GRID_CLASS =
  'xl:grid-cols-[128px_minmax(0,1fr)_88px_112px_188px_208px_24px] xl:gap-4';

function formatCompactAmount(yuan: number): string {
  if (!Number.isFinite(yuan) || yuan <= 0) return '0';
  const rounded = Math.round(yuan * 100) / 100;
  if (rounded >= 100) {
    return Math.round(rounded).toLocaleString('en-US', { maximumFractionDigits: 0 });
  }
  return rounded.toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 2 });
}

function inferFileKind(path: string): { kind: 'video' | 'danmaku' | 'cover'; label: string } {
  const lower = path.toLowerCase();
  if (lower.endsWith('.xml') || lower.endsWith('.jsonl') || lower.endsWith('.ass')) {
    return { kind: 'danmaku', label: '彈幕' };
  }
  if (
    lower.endsWith('.jpg') ||
    lower.endsWith('.jpeg') ||
    lower.endsWith('.png') ||
    lower.endsWith('.webp')
  ) {
    return { kind: 'cover', label: '封面' };
  }
  return { kind: 'video', label: '影片' };
}

export function StreamerSessionsList({
  sessions,
  total,
  page,
  pageSize,
  loading,
  onPageChange,
  failedByFileKey,
  retryingKeys,
  onRetryFile,
  onMergeSessionFiles,
}: StreamerSessionsListProps) {
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<'' | HistorySessionStatus>('');
  const [expandedIds, setExpandedIds] = useState<Set<number>>(() => new Set());
  const [detailCache, setDetailCache] = useState<Record<number, HistorySessionDetail>>({});
  const [loadingDetails, setLoadingDetails] = useState<Set<number>>(() => new Set());
  const [detailErrors, setDetailErrors] = useState<Record<number, string>>({});

  const fetchDetail = useCallback(async (sessionId: number) => {
    setLoadingDetails((prev) => new Set(prev).add(sessionId));
    setDetailErrors((prev) => {
      if (!(sessionId in prev)) return prev;
      const next = { ...prev };
      delete next[sessionId];
      return next;
    });
    try {
      const detail = await api.getHistorySessionDetail(sessionId, 240);
      setDetailCache((prev) => ({ ...prev, [sessionId]: detail }));
    } catch (err) {
      setDetailErrors((prev) => ({
        ...prev,
        [sessionId]: err instanceof Error ? err.message : '載入場次明細失敗',
      }));
    } finally {
      setLoadingDetails((prev) => {
        const next = new Set(prev);
        next.delete(sessionId);
        return next;
      });
    }
  }, []);

  const {
    activeJobsByPath: remuxActiveJobsByPath,
    submittingPaths: remuxSubmittingPaths,
    startRemuxFile,
  } = useInlineRemux(() => {
    expandedIds.forEach((sid) => {
      void fetchDetail(sid);
    });
  });

  const toggleExpand = (sessionId: number) => {
    const isCurrentlyOpen = expandedIds.has(sessionId);
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(sessionId)) next.delete(sessionId);
      else next.add(sessionId);
      return next;
    });

    if (!isCurrentlyOpen && !detailCache[sessionId] && !loadingDetails.has(sessionId)) {
      void fetchDetail(sessionId);
    }
  };

  const filteredSessions = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return sessions.filter((s) => {
      if (statusFilter) {
        if (statusFilter === 'interrupted') {
          if (!s.is_interrupted && s.status !== 'interrupted') return false;
        } else if (s.status !== statusFilter) {
          return false;
        }
      }
      if (!q) return true;
      const allTitles = [s.title, ...(s.title_history ?? []).map((t) => t.title)]
        .join('\n')
        .toLowerCase();
      return allTitles.includes(q);
    });
  }, [sessions, searchQuery, statusFilter]);

  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const rangeStart = total === 0 ? 0 : page * pageSize + 1;
  const rangeEnd = Math.min(total, (page + 1) * pageSize);

  return (
    <div className="space-y-3">
      {/* Toolbar: title search + status filter */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
          <div className="relative w-full sm:w-auto">
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2"
              style={{ color: 'var(--text-muted)' }}
            />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="搜尋本頁標題（含中途改過的標題）..."
              aria-label="搜尋場次標題"
              className="min-h-[38px] w-full max-w-full rounded-md border pr-2.5 pl-8 text-xs sm:h-8 sm:min-h-0 sm:w-64"
              style={{
                background: 'var(--bg-elevated)',
                borderColor: 'var(--border-strong)',
                color: 'var(--text-primary)',
              }}
            />
          </div>

          <div
            role="group"
            aria-label="狀態篩選"
            className="flex flex-wrap items-center gap-0.5 rounded-md border p-0.5"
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
                  onClick={() => setStatusFilter(opt.value)}
                  className="h-7 rounded px-2 text-xs font-medium transition-colors"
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
        </div>

        <span className="text-xs" style={{ color: 'var(--text-muted)' }}>
          顯示 {filteredSessions.length} / {sessions.length} 場（點擊任一場次展開詳情）
        </span>
      </div>

      {/* Session Rows */}
      {loading && sessions.length === 0 ? (
        <div
          className="flex items-center justify-center gap-2 rounded-lg border py-12 text-sm"
          style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
        >
          <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin" />
          正在載入場次清單...
        </div>
      ) : filteredSessions.length === 0 ? (
        <div
          className="rounded-lg border py-12 text-center text-sm"
          style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
        >
          {sessions.length === 0
            ? '此時間範圍內尚無錄播場次紀錄。'
            : '沒有符合搜尋或篩選條件的場次。'}
        </div>
      ) : (
        <div className="space-y-2">
          {/* Subtle aligned column header (shares exact xl grid with session rows) */}
          <div
            aria-hidden="true"
            className={`hidden items-center border border-b-[var(--border-subtle)] border-x-transparent border-t-transparent px-3.5 pb-1.5 text-[11px] font-medium xl:grid ${SESSION_ROW_GRID_CLASS}`}
            style={{ color: 'var(--text-muted)' }}
          >
            <div>開播時間</div>
            <div>直播標題</div>
            <div className="text-right">時長／大小</div>
            <div className="text-right">互動／彈幕</div>
            <div className="text-right">艦／SC／禮</div>
            <div className="pl-4 text-right">總流水</div>
            <div />
          </div>

          {filteredSessions.map((session) => {
            const isOpen = expandedIds.has(session.id);
            const detail = detailCache[session.id];
            const isDetailLoading = loadingDetails.has(session.id);
            const detailError = detailErrors[session.id];
            const st = getSessionStatusBadge(session);
            const pp = getPostprocessBadge(session.postprocess_status);
            const titleHistory = detail?.title_history ?? session.title_history ?? [];
            const titleChanges = Math.max(0, titleHistory.length - 1);
            const isOngoing =
              session.status === 'recording' ||
              (session.status === 'danmaku_only' && session.ended_at == null);
            const sessionGuardTierSum =
              (session.guard_governor_count ?? 0) +
              (session.guard_admiral_count ?? 0) +
              (session.guard_captain_count ?? 0);
            const detailGuardTierSum =
              (detail?.guard_governor_count ?? 0) +
              (detail?.guard_admiral_count ?? 0) +
              (detail?.guard_captain_count ?? 0);
            const detailHasStaleRevenue =
              isOngoing &&
              detail != null &&
              ((session.total_revenue_yuan != null &&
                (detail.total_revenue_yuan == null ||
                  detail.total_revenue_yuan < session.total_revenue_yuan)) ||
                (sessionGuardTierSum > 0 && detailGuardTierSum === 0));
            const revSrc = detail && !detailHasStaleRevenue ? detail : session;
            const totalRevenue = revSrc.total_revenue_yuan ?? session.total_revenue_yuan;
            const guardRevenue = revSrc.guard_revenue_yuan ?? session.guard_revenue_yuan;
            const scRevenue = revSrc.sc_revenue_yuan ?? session.sc_revenue_yuan;
            const giftRevenue = revSrc.gift_revenue_yuan ?? session.gift_revenue_yuan;
            const guardTierSource: GuardTierFields = {
              guard_count: session.guard_count,
              guard_revenue_yuan: guardRevenue,
              guard_governor_count: revSrc.guard_governor_count ?? session.guard_governor_count,
              guard_admiral_count: revSrc.guard_admiral_count ?? session.guard_admiral_count,
              guard_captain_count: revSrc.guard_captain_count ?? session.guard_captain_count,
              guard_governor_revenue_yuan:
                revSrc.guard_governor_revenue_yuan ?? session.guard_governor_revenue_yuan,
              guard_admiral_revenue_yuan:
                revSrc.guard_admiral_revenue_yuan ?? session.guard_admiral_revenue_yuan,
              guard_captain_revenue_yuan:
                revSrc.guard_captain_revenue_yuan ?? session.guard_captain_revenue_yuan,
              guard_months: revSrc.guard_months ?? session.guard_months,
              guard_has_annual: revSrc.guard_has_annual ?? session.guard_has_annual,
              guard_governor_months:
                revSrc.guard_governor_months ?? session.guard_governor_months,
              guard_admiral_months:
                revSrc.guard_admiral_months ?? session.guard_admiral_months,
              guard_captain_months:
                revSrc.guard_captain_months ?? session.guard_captain_months,
              guard_governor_has_annual:
                revSrc.guard_governor_has_annual ?? session.guard_governor_has_annual,
              guard_admiral_has_annual:
                revSrc.guard_admiral_has_annual ?? session.guard_admiral_has_annual,
              guard_captain_has_annual:
                revSrc.guard_captain_has_annual ?? session.guard_captain_has_annual,
              guard_governor_annual_count:
                revSrc.guard_governor_annual_count ?? session.guard_governor_annual_count,
              guard_admiral_annual_count:
                revSrc.guard_admiral_annual_count ?? session.guard_admiral_annual_count,
              guard_captain_annual_count:
                revSrc.guard_captain_annual_count ?? session.guard_captain_annual_count,
            };
            const activeGuardTiers = getActiveGuardTiers(guardTierSource);
            const guardMultiMonth = getGuardMultiMonthBadge(guardTierSource);
            const revenueBreakdown =
              totalRevenue != null
                ? formatRevenueBreakdown(guardTierSource, guardRevenue, scRevenue, giftRevenue)
                : undefined;
            const revenueSegments = getSortedRevenueSegments(guardRevenue, scRevenue, giftRevenue);
            const revenueSegTotal = revenueSegments.reduce((sum, seg) => sum + seg.amount, 0);

            return (
              <div
                key={session.id}
                className="overflow-hidden rounded-lg border transition-colors"
                style={{
                  background: 'var(--bg-surface)',
                  borderColor: st.interrupted ? 'var(--danger)' : 'var(--border-subtle)',
                }}
              >
                {/* Level-2 Session Row */}
                <button
                  type="button"
                  onClick={() => toggleExpand(session.id)}
                  aria-expanded={isOpen}
                  className={`grid w-full grid-cols-1 items-center gap-2 px-3.5 py-2.5 text-left transition-colors hover:bg-[var(--bg-hover)] ${SESSION_ROW_GRID_CLASS}`}
                >
                  {/* Start time */}
                  <div className="flex items-center justify-between gap-2 xl:block">
                    <div className="font-mono-num text-xs" style={{ color: 'var(--text-secondary)' }}>
                      {formatShortDateTime(session.started_at)}
                    </div>
                    <ChevronDown
                      aria-hidden="true"
                      className={`h-4 w-4 shrink-0 transition-transform duration-150 xl:hidden ${isOpen ? 'rotate-180' : ''}`}
                      style={{ color: 'var(--text-muted)' }}
                    />
                  </div>

                  {/* Title & badges */}
                  <div className="min-w-0">
                    <div
                      className="line-clamp-2 text-sm font-semibold xl:line-clamp-none xl:truncate"
                      style={{ color: 'var(--text-primary)' }}
                      title={session.title || '（無標題）'}
                    >
                      {session.title || '（無標題）'}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5">
                      <span
                        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-semibold"
                        style={{ background: st.bg, color: st.color }}
                      >
                        {st.interrupted && <AlertTriangle aria-hidden="true" className="h-3 w-3" />}
                        {st.label}
                      </span>

                      {session.quality_number && (
                        <span
                          className="rounded px-1.5 py-0.5 text-[11px] font-medium"
                          style={
                            session.is_transcoded
                              ? { background: 'var(--warn-soft)', color: 'var(--warn)' }
                              : { background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }
                          }
                          title={session.is_transcoded ? 'Bilibili 二壓轉碼串流' : undefined}
                        >
                          {formatQualityLabel(session.quality_number, session.is_transcoded)}
                        </span>
                      )}

                      {titleChanges > 0 && (
                        <span
                          className="rounded border px-1.5 py-0.5 text-[11px] font-medium"
                          style={{
                            background: 'var(--bg-subtle)',
                            borderColor: 'var(--border-subtle)',
                            color: 'var(--text-secondary)',
                          }}
                          title={titleHistory.map((t) => t.title).join(' → ')}
                        >
                          改過 {titleChanges} 次標題
                        </span>
                      )}

                      {(detail?.was_resumed_from_skip ?? session.was_resumed_from_skip) && (
                        <span
                          className="rounded px-1.5 py-0.5 text-[11px] font-medium"
                          style={{ background: 'var(--info-soft)', color: 'var(--info)' }}
                          title="本場曾設定跳過錄製，後續已恢復錄製"
                        >
                          曾跳過後恢復
                        </span>
                      )}

                      {!st.interrupted && session.health_summary && (
                        <span
                          className="max-w-full truncate rounded px-1.5 py-0.5 text-[11px] font-medium xl:max-w-[16rem]"
                          style={{
                            background:
                              session.health_status === 'error'
                                ? 'var(--danger-soft)'
                                : 'var(--warn-soft)',
                            color:
                              session.health_status === 'error' ? 'var(--danger)' : 'var(--warn)',
                          }}
                          title={session.health_summary}
                        >
                          {session.health_summary}
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Mobile/tablet/narrow-desktop metrics row; unwrapped into fixed grid cols 3-6 on xl+ */}
                  <div className="grid w-full grid-cols-[auto_1fr_auto] gap-x-2 gap-y-2 xl:contents">
                    {/* Duration + Size */}
                    <div className="font-mono-num whitespace-nowrap text-left text-xs xl:text-right">
                      <div className="font-medium" style={{ color: 'var(--text-primary)' }}>
                        {formatDuration(session.duration_sec)}
                      </div>
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {session.status === 'danmaku_only' ? '—' : formatBytes(session.total_size)}
                      </div>
                    </div>

                    {/* Interacting users + danmu */}
                    <div className="font-mono-num whitespace-nowrap text-center text-xs xl:text-right">
                      <div
                        className="inline-flex items-center gap-1 font-medium xl:justify-end"
                        style={{ color: 'var(--text-primary)' }}
                      >
                        <Users aria-hidden="true" className="h-3 w-3" style={{ color: 'var(--text-muted)' }} />
                        {session.interacting_users != null
                          ? `${session.interacting_users.toLocaleString()} 人`
                          : '—'}
                      </div>
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {session.interacting_users != null || (session.danmu_count ?? 0) > 0
                          ? `${(session.danmu_count ?? 0).toLocaleString()} 條彈幕`
                          : '無彈幕統計'}
                      </div>
                    </div>

                    {/* Guard / SC / Gift summary (preserves 艦 / SC / 禮 order) */}
                    <div className="font-mono-num text-right text-xs xl:text-right">
                      <div
                        className="flex flex-wrap items-center justify-end gap-x-1.5 gap-y-0.5 font-medium"
                        style={{ color: 'var(--text-primary)' }}
                      >
                        {session.interacting_users != null || (session.guard_count ?? 0) > 0 ? (
                          activeGuardTiers.length > 0 ? (
                            activeGuardTiers.map((t, idx) => (
                              <span key={t.key} className="inline-flex items-center whitespace-nowrap">
                                {idx > 0 && <span className="mr-1">·</span>}
                                <span title={t.tooltip}>
                                  {t.label} {t.count.toLocaleString()}
                                </span>
                              </span>
                            ))
                          ) : (
                            <span
                              title={
                                guardMultiMonth
                                  ? `${guardMultiMonth.label} · ${guardMultiMonth.tooltip}`
                                  : undefined
                              }
                            >
                              {formatGuardCountSummary(guardTierSource)}
                            </span>
                          )
                        ) : (
                          '—'
                        )}
                      </div>
                      <div className="whitespace-nowrap text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {session.interacting_users != null ||
                        (session.sc_count ?? 0) > 0 ||
                        (session.gift_count ?? 0) > 0
                          ? `SC ${(session.sc_count ?? 0).toLocaleString()} · 禮 ${(session.gift_count ?? 0).toLocaleString()}`
                          : session.file_count > 0
                            ? `${session.file_count} 個檔案`
                            : '—'}
                      </div>
                    </div>

                    {/* Total revenue summary (fixed slot: 3 aligned layers + muted empty track when unavailable) */}
                    <div
                      className="font-mono-num col-span-3 min-w-0 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-2.5 py-1.5 text-xs xl:col-span-1 xl:rounded-none xl:border-0 xl:border-l xl:border-[var(--border-subtle)] xl:bg-transparent xl:px-0 xl:py-0 xl:pl-4 xl:text-right"
                      title={revenueBreakdown}
                    >
                      <div className="flex items-baseline justify-between gap-2 xl:justify-end">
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
                              totalRevenue != null && totalRevenue > 0
                                ? 'var(--text-primary)'
                                : 'var(--text-muted)',
                          }}
                        >
                          {formatRmb(totalRevenue)}
                        </span>
                      </div>
                      {revenueSegments.length > 0 && revenueSegTotal > 0 ? (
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
                            className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] whitespace-nowrap xl:justify-end"
                            style={{ color: 'var(--text-muted)' }}
                          >
                            {revenueSegments.map((seg) => (
                              <span key={seg.key} className="inline-flex items-center gap-1">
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
                      ) : (
                        <>
                          <div
                            aria-hidden="true"
                            className="mt-1 h-[3px] w-full rounded-full"
                            style={{ background: 'var(--border-subtle)' }}
                          />
                          <div
                            className="mt-1 text-[11px] whitespace-nowrap xl:text-right"
                            style={{ color: 'var(--text-muted)' }}
                          >
                            {totalRevenue === 0 ? '無流水紀錄' : '無統計'}
                          </div>
                        </>
                      )}
                    </div>
                  </div>

                  {/* Chevron */}
                  <div className="hidden justify-center xl:flex" style={{ color: 'var(--text-muted)' }}>
                    <ChevronDown
                      aria-hidden="true"
                      className={`h-4 w-4 transition-transform duration-150 ${isOpen ? 'rotate-180' : ''}`}
                    />
                  </div>
                </button>

                {/* Level-3 Inline Detail Drawer */}
                {isOpen && (
                  <div
                    className="space-y-3 border-t px-4 py-3"
                    style={{
                      borderColor: 'var(--border-subtle)',
                      background: 'var(--bg-subtle)',
                    }}
                  >
                    {/* Interrupt reason banner */}
                    {st.interrupted && (
                      <div
                        className="flex flex-wrap items-start gap-2 rounded-md border px-3 py-2 text-xs"
                        style={{
                          background: 'var(--danger-soft)',
                          borderColor: 'var(--danger)',
                          color: 'var(--danger)',
                        }}
                      >
                        <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" />
                        <div className="space-y-0.5">
                          <div className="font-semibold">
                            異常中斷原因：{session.interrupted_reason || '未記錄明確中斷原因'}
                          </div>
                          <div className="font-mono-num">
                            最後存活時間：{formatTimestamp(session.last_heartbeat_at)}
                          </div>
                        </div>
                      </div>
                    )}

                    {/* Health warning banner (non-interrupted) */}
                    {!st.interrupted && session.health_summary && (
                      <div
                        className="flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-xs"
                        style={{
                          background:
                            session.health_status === 'error'
                              ? 'var(--danger-soft)'
                              : 'var(--warn-soft)',
                          borderColor:
                            session.health_status === 'error' ? 'var(--danger)' : 'var(--warn)',
                          color:
                            session.health_status === 'error' ? 'var(--danger)' : 'var(--warn)',
                        }}
                      >
                        <AlertTriangle aria-hidden="true" className="h-3.5 w-3.5 shrink-0" />
                        <span className="font-semibold">過程體檢提醒：</span>
                        <span>{session.health_summary}</span>
                      </div>
                    )}

                    {/* Rate Trend Chart (full parity with Global History) */}
                    <div
                      className="rounded-md border p-3"
                      style={{
                        background: 'var(--bg-surface)',
                        borderColor: 'var(--border-subtle)',
                      }}
                    >
                      <div
                        className="mb-2 text-xs font-semibold"
                        style={{ color: 'var(--text-secondary)' }}
                      >
                        單場速率趨勢曲線
                      </div>
                      <RateTrendChart
                        points={detail?.metrics ?? []}
                        loading={isDetailLoading}
                        startTs={detail?.started_at ?? session.started_at}
                        endTs={
                          detail?.ended_at ??
                          detail?.last_heartbeat_at ??
                          session.ended_at ??
                          session.last_heartbeat_at
                        }
                        interruptedAt={
                          st.interrupted
                            ? (detail?.last_heartbeat_at ?? session.last_heartbeat_at)
                            : null
                        }
                        emptyText="此場次無速率取樣資料。"
                      />
                    </div>

                    <div className="grid gap-3 lg:grid-cols-2">
                      {/* Interaction Stats Card (from Demo) */}
                      <div
                        className="rounded-md border p-3 text-xs"
                        style={{
                          background: 'var(--bg-surface)',
                          borderColor: 'var(--border-subtle)',
                        }}
                      >
                        <div
                          className="mb-2 font-semibold"
                          style={{ color: 'var(--text-secondary)' }}
                        >
                          本場互動統計
                        </div>
                        <div className="grid grid-cols-1 gap-x-6 gap-y-2 sm:grid-cols-2">
                          <div className="flex items-center justify-between gap-2">
                            <span style={{ color: 'var(--text-muted)' }}>不重複互動人數</span>
                            <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
                              {session.interacting_users != null
                                ? `${session.interacting_users.toLocaleString()} 人`
                                : '—'}
                            </span>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span style={{ color: 'var(--text-muted)' }}>彈幕總數</span>
                            <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
                              {session.interacting_users != null || (session.danmu_count ?? 0) > 0
                                ? `${(session.danmu_count ?? 0).toLocaleString()} 條`
                                : '—'}
                            </span>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span style={{ color: 'var(--text-muted)' }}>SC 醒目留言</span>
                            <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
                              {session.interacting_users != null || (session.sc_count ?? 0) > 0
                                ? `${(session.sc_count ?? 0).toLocaleString()} 筆`
                                : '—'}
                            </span>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>上艦／禮物</span>
                            <span className="font-mono-num min-w-0 text-right font-semibold" style={{ color: 'var(--text-primary)' }}>
                              {session.interacting_users != null ||
                              (session.guard_count ?? 0) > 0 ||
                              (session.gift_count ?? 0) > 0
                                ? `${formatGuardCountDetail(guardTierSource)} / ${(session.gift_count ?? 0).toLocaleString()} 禮`
                                : '—'}
                            </span>
                          </div>
                        </div>
                        {totalRevenue != null && (
                          <div
                            className="mt-2.5 border-t pt-2.5"
                            style={{ borderColor: 'var(--border-subtle)' }}
                          >
                            <div className="flex flex-wrap items-baseline justify-between gap-2">
                              <span style={{ color: 'var(--text-muted)' }}>本場預估總流水</span>
                              <span
                                className="font-mono-num text-sm font-semibold"
                                style={{
                                  color:
                                    totalRevenue > 0
                                      ? 'var(--text-primary)'
                                      : 'var(--text-muted)',
                                }}
                              >
                                {formatRmb(totalRevenue)}
                              </span>
                            </div>
                            {totalRevenue > 0 && (
                              <div
                                className="font-mono-num mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px]"
                                style={{ color: 'var(--text-secondary)' }}
                              >
                                <GuardRevenueItems
                                  tiers={activeGuardTiers}
                                  multiMonth={guardMultiMonth}
                                  guardRevenue={guardRevenue}
                                />
                                <span>SC {formatRmb(scRevenue ?? 0)}</span>
                                <span>禮物 {formatRmb(giftRevenue ?? 0)}</span>
                              </div>
                            )}
                            <div
                              className="mt-1 text-[11px]"
                              style={{ color: 'var(--text-muted)' }}
                            >
                              依實際送出禮物與盲盒爆出價值計算，不含未送出紅包；上艦優先採實付價
                            </div>
                          </div>
                        )}
                        {session.interacting_users == null && (
                          <div
                            className="mt-2 border-t pt-1.5 text-[11px]"
                            style={{
                              borderColor: 'var(--border-subtle)',
                              color: 'var(--text-muted)',
                            }}
                          >
                            此舊場次尚未保存彈幕統計（或原彈幕檔已移走）；之後新錄製的場次會自動永久記進歷史資料庫。
                          </div>
                        )}
                      </div>

                      {/* Rate & Health Summary (balanced 4x2 grid, no col-span-2 stretch) */}
                      <div
                        className="rounded-md border p-3 text-xs"
                        style={{
                          background: 'var(--bg-surface)',
                          borderColor: 'var(--border-subtle)',
                        }}
                      >
                        <div
                          className="mb-2 font-semibold"
                          style={{ color: 'var(--text-secondary)' }}
                        >
                          速率與過程摘要
                        </div>
                        <div className="grid grid-cols-1 gap-x-6 gap-y-2 sm:grid-cols-2">
                          <div className="flex items-center justify-between gap-2">
                            <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>開始時間</span>
                            <span className="font-mono-num min-w-0 break-words text-right" style={{ color: 'var(--text-primary)' }}>
                              {formatTimestamp(session.started_at)}
                            </span>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>結束時間</span>
                            <span className="font-mono-num min-w-0 break-words text-right" style={{ color: 'var(--text-primary)' }}>
                              {formatTimestamp(session.ended_at ?? session.last_heartbeat_at)}
                            </span>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>下載速率（均／峰）</span>
                            <span className="font-mono-num min-w-0 break-words text-right font-medium" style={{ color: 'var(--text-primary)' }}>
                              {formatRate(session.avg_dl_rate)} / {formatRate(session.peak_dl_rate)}
                            </span>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>寫入速率（均／峰）</span>
                            <span className="font-mono-num min-w-0 break-words text-right font-medium" style={{ color: 'var(--text-primary)' }}>
                              {formatRate(session.avg_rec_rate)} / {formatRate(session.peak_rec_rate)}
                            </span>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>重連／假死重啟</span>
                            <span className="font-mono-num min-w-0 break-words text-right" style={{ color: 'var(--text-primary)' }}>
                              {session.reconnect_count ?? 0} 次 / {session.stall_restart_count ?? 0} 次
                            </span>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>漏片／遺失時長</span>
                            <span className="font-mono-num min-w-0 break-words text-right" style={{ color: 'var(--text-primary)' }}>
                              {session.lost_segments ?? 0} 個 / {(session.lost_duration_sec ?? 0).toFixed(1)} 秒
                            </span>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>轉檔狀態</span>
                            <span
                              className="min-w-0 break-words rounded px-1.5 py-0.5 text-right font-medium"
                              style={{ background: pp.bg, color: pp.color }}
                            >
                              {pp.label}
                            </span>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>串流畫質／格式</span>
                            {session.quality_number || session.stream_format ? (
                              <span className="inline-flex min-w-0 flex-wrap items-center justify-end gap-1.5 break-words text-right">
                                {session.quality_number && (
                                  <span
                                    className="rounded px-1.5 py-0.5 font-semibold"
                                    style={
                                      session.is_transcoded
                                        ? { background: 'var(--warn-soft)', color: 'var(--warn)' }
                                        : { color: 'var(--text-primary)' }
                                    }
                                    title={
                                      session.is_transcoded ? 'Bilibili 二壓轉碼串流' : undefined
                                    }
                                  >
                                    {formatQualityLabel(
                                      session.quality_number,
                                      session.is_transcoded
                                    )}
                                  </span>
                                )}
                                {session.stream_format && (
                                  <span
                                    className="font-mono-num"
                                    style={{ color: 'var(--text-secondary)' }}
                                  >
                                    {formatStreamFormat(session.stream_format)}
                                  </span>
                                )}
                              </span>
                            ) : (
                              <span className="font-mono-num min-w-0 break-words text-right" style={{ color: 'var(--text-muted)' }}>—</span>
                            )}
                          </div>
                        </div>
                        {session.postprocess_summary && (
                          <div
                            className="mt-2 border-t pt-1.5 text-xs"
                            style={{
                              borderColor: 'var(--border-subtle)',
                              color: pp.isError ? 'var(--danger)' : 'var(--text-secondary)',
                            }}
                          >
                            後處理備註：{session.postprocess_summary}
                          </div>
                        )}
                      </div>

                      {/* Title change timeline (only when changed mid-stream) */}
                      {titleHistory.length > 1 && (
                        <div
                          className="rounded-md border p-3 text-xs lg:col-span-2"
                          style={{
                            background: 'var(--bg-surface)',
                            borderColor: 'var(--border-subtle)',
                          }}
                        >
                          <div
                            className="mb-2 font-semibold"
                            style={{ color: 'var(--text-secondary)' }}
                          >
                            中途標題變更時間軸（共 {titleChanges} 次變更）
                          </div>
                          <ul className="m-0 list-none space-y-1.5 p-0">
                            {titleHistory.map((entry, idx) => {
                              const offsetSec = Math.max(0, entry.ts - session.started_at);
                              return (
                                <li
                                  key={`${entry.ts}-${idx}`}
                                  className="flex flex-wrap items-baseline gap-2"
                                >
                                  <span
                                    className="font-mono-num shrink-0 font-semibold"
                                    style={{ color: 'var(--accent-strong)' }}
                                  >
                                    {idx === 0 ? '00:00:00' : `+${formatDuration(offsetSec)}`}
                                  </span>
                                  <span
                                    className="font-mono-num shrink-0"
                                    style={{ color: 'var(--text-muted)' }}
                                  >
                                    ({formatWallTime(entry.ts)})
                                  </span>
                                  <span style={{ color: 'var(--text-primary)' }}>
                                    {entry.title}
                                  </span>
                                </li>
                              );
                            })}
                          </ul>
                        </div>
                      )}
                    </div>

                    {/* Recorded Files List (lazily fetched) */}
                    <div
                      className="rounded-md border p-3 text-xs"
                      style={{
                        background: 'var(--bg-surface)',
                        borderColor: 'var(--border-subtle)',
                      }}
                    >
                      <div
                        className="mb-2 flex items-center justify-between gap-2 font-semibold"
                        style={{ color: 'var(--text-secondary)' }}
                      >
                        <span className="inline-flex items-center gap-1.5">
                          <FileVideo aria-hidden="true" className="h-3.5 w-3.5" />
                          錄製檔案清單
                          {detail ? `（${detail.files.length}）` : ''}
                        </span>
                        <div className="flex items-center gap-1.5">
                          {detail &&
                            session.status !== 'danmaku_only' &&
                            detail.status !== 'danmaku_only' &&
                            detail.files.length >= 2 &&
                            onMergeSessionFiles && (
                            <button
                              type="button"
                              onClick={() =>
                                onMergeSessionFiles(
                                  detail.files
                                    .map((f) => f.result_path || f.source_path)
                                    .filter((p): p is string => Boolean(p))
                                )
                              }
                              className="inline-flex h-6 cursor-pointer items-center gap-1 rounded border px-2 text-[11px] font-medium transition-colors hover:bg-[var(--bg-hover)]"
                              style={{
                                borderColor: 'var(--border-strong)',
                                background: 'var(--bg-canvas)',
                                color: 'var(--text-primary)',
                              }}
                            >
                              <Layers aria-hidden="true" className="h-3 w-3" style={{ color: 'var(--accent)' }} />
                              合併本場分段
                            </button>
                          )}
                          {detailError && (
                            <button
                              type="button"
                              onClick={() => void fetchDetail(session.id)}
                              className="rounded border px-2 py-0.5 text-[11px] font-medium hover:bg-[var(--bg-hover)]"
                              style={{
                                borderColor: 'var(--border-strong)',
                                color: 'var(--text-primary)',
                              }}
                            >
                              重新載入
                            </button>
                          )}
                        </div>
                      </div>

                      {isDetailLoading ? (
                        <div
                          className="flex items-center gap-2 py-3"
                          style={{ color: 'var(--text-muted)' }}
                        >
                          <Loader2 aria-hidden="true" className="h-3.5 w-3.5 animate-spin" />
                          正在載入檔案明細...
                        </div>
                      ) : detailError ? (
                        <div className="py-2" style={{ color: 'var(--danger)' }}>
                          {detailError}
                        </div>
                      ) : !detail || detail.files.length === 0 ? (
                        <div className="py-2" style={{ color: 'var(--text-muted)' }}>
                          {session.status === 'danmaku_only' || detail?.status === 'danmaku_only'
                            ? '本場已跳過錄影，僅保留內部彈幕封存與互動統計。'
                            : '此場次尚未記錄任何錄製檔案。'}
                        </div>
                      ) : (
                        <div
                          className="divide-y rounded border"
                          style={{
                            borderColor: 'var(--border-subtle)',
                            background: 'var(--bg-canvas)',
                          }}
                        >
                          {detail.files.map((file) => {
                            const displayPath = file.result_path || file.source_path;
                            const fk = inferFileKind(displayPath);
                            const filePp = getPostprocessBadge(file.postprocess_status);
                            const matchedFailed =
                              file.postprocess_status === 'failed'
                                ? failedByFileKey.get(
                                    `${file.room_id}:${normalizePathKey(file.source_path)}`
                                  )
                                : undefined;
                            const isFileRetrying =
                              matchedFailed != null && retryingKeys.has(`file:${matchedFailed.id}`);
                            return (
                              <div
                                key={file.id}
                                className="flex flex-col gap-1.5 px-3 py-2 sm:flex-row sm:items-center sm:justify-between"
                                style={{ borderColor: 'var(--border-subtle)' }}
                              >
                                <div className="min-w-0 flex-1">
                                  <div className="flex items-center gap-1.5">
                                    <span
                                      className="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-medium"
                                      style={{
                                        background: 'var(--bg-subtle)',
                                        color: 'var(--text-secondary)',
                                      }}
                                    >
                                      {fk.kind === 'danmaku' ? (
                                        <MessageSquareText aria-hidden="true" className="h-3 w-3" />
                                      ) : fk.kind === 'cover' ? (
                                        <FileImage aria-hidden="true" className="h-3 w-3" />
                                      ) : (
                                        <FileText aria-hidden="true" className="h-3 w-3" />
                                      )}
                                      {fk.label}
                                    </span>
                                    <span
                                      className="font-mono-num truncate font-medium"
                                      style={{ color: 'var(--text-primary)' }}
                                      title={displayPath}
                                    >
                                      {basename(displayPath)}
                                    </span>
                                  </div>
                                  <div
                                    className="font-mono-num mt-0.5 truncate text-[11px]"
                                    style={{ color: 'var(--text-muted)' }}
                                    title={displayPath}
                                  >
                                    {displayPath}
                                  </div>
                                  {file.postprocess_error && (
                                    <div
                                      className="mt-0.5 break-words text-[11px]"
                                      style={{ color: 'var(--danger)' }}
                                    >
                                      錯誤：{file.postprocess_error}
                                    </div>
                                  )}
                                </div>

                                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 sm:shrink-0">
                                  <span
                                    className="font-mono-num"
                                    style={{ color: 'var(--text-secondary)' }}
                                  >
                                    {formatBytes(file.file_size)}
                                  </span>
                                  {file.postprocess_status !== 'none' && (
                                    <span
                                      className="rounded px-1.5 py-0.5 text-[11px] font-medium"
                                      style={{ background: filePp.bg, color: filePp.color }}
                                    >
                                      {filePp.label}
                                    </span>
                                  )}
                                  {matchedFailed && (
                                    <button
                                      type="button"
                                      disabled={isFileRetrying}
                                      onClick={() => {
                                        void onRetryFile(matchedFailed).then(() => {
                                          void fetchDetail(session.id);
                                        });
                                      }}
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
                                  {session.status !== 'danmaku_only' &&
                                    detail.status !== 'danmaku_only' && (
                                      <RemuxFileButton
                                        displayPath={displayPath}
                                        postprocessStatus={file.postprocess_status}
                                        sessionStatus={
                                          session.status === 'recording' || detail.status === 'recording'
                                            ? 'recording'
                                            : detail.status
                                        }
                                        hasFailedRetry={Boolean(matchedFailed)}
                                        activeJobsByPath={remuxActiveJobsByPath}
                                        submittingPaths={remuxSubmittingPaths}
                                        onRemux={(path) => void startRemuxFile(path)}
                                      />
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
              </div>
            );
          })}
        </div>
      )}

      {/* Pagination */}
      {total > pageSize && (
        <HistoryPagination
          page={page}
          totalPages={totalPages}
          total={total}
          rangeStart={rangeStart}
          rangeEnd={rangeEnd}
          unitLabel="場"
          loading={loading}
          onPageChange={onPageChange}
          className="pt-1"
        />
      )}
    </div>
  );
}
