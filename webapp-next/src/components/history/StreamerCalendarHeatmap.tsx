import { useEffect, useMemo, useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import type { StreamerCalendarDay } from '../../types/api';

interface StreamerCalendarHeatmapProps {
  calendar: StreamerCalendarDay[];
}

interface MonthSummary {
  key: string; // YYYY-MM
  year: number;
  month: number; // 1..12
  shortLabel: string; // e.g. 12月
  fullLabel: string; // e.g. 2026 年 12 月
  liveDays: number;
  recDays: number;
  skipOnlyDays: number;
  liveSec: number;
  recSec: number;
  maxDay: {
    dateKey: string;
    shortDate: string;
    liveSec: number;
    sessions: number;
    skippedOnly: boolean;
  } | null;
}

interface CalendarSlot {
  dateKey: string;
  year: number;
  month: number;
  day: number;
  inMonth: boolean;
  isToday: boolean;
  isFuture: boolean;
  data: StreamerCalendarDay | null;
}

const WEEKDAY_HEADERS = ['日', '一', '二', '三', '四', '五', '六'] as const;

const REC_BG_BY_LEVEL: ReadonlyArray<string> = [
  'var(--cal-cell-bg)',
  'var(--cal-rec-1)',
  'var(--cal-rec-2)',
  'var(--cal-rec-3)',
  'var(--cal-rec-4)',
];

function toDateKey(year: number, month: number, day: number): string {
  return `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

function toMonthKey(year: number, month: number): string {
  return `${year}-${String(month).padStart(2, '0')}`;
}

function resolveDayLiveSec(item: StreamerCalendarDay | null | undefined): number {
  if (!item) return 0;
  if (typeof item.live_duration_sec === 'number' && Number.isFinite(item.live_duration_sec)) {
    return Math.max(0, item.live_duration_sec);
  }
  const rec = Math.max(0, item.duration_sec ?? 0);
  const skip = Math.max(0, item.danmaku_only_duration_sec ?? 0);
  return rec + skip;
}

function durationLevel(seconds: number): number {
  if (seconds <= 0) return 0;
  if (seconds < 3600) return 1;
  if (seconds < 7200) return 2;
  if (seconds < 14400) return 3;
  return 4;
}

function formatDayDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '0 分';
  const totalMin = Math.round(seconds / 60);
  const hrs = Math.floor(totalMin / 60);
  const mins = totalMin % 60;
  if (hrs <= 0) return `${Math.max(1, mins)} 分`;
  if (mins === 0) return `${hrs} 小時`;
  return `${hrs} 小時 ${mins} 分`;
}

function formatShortDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '0m';
  const totalMin = Math.round(seconds / 60);
  if (totalMin < 60) return `${Math.max(1, totalMin)}m`;
  const hrs = seconds / 3600;
  return `${hrs.toFixed(1)}h`;
}

function formatCompactMonthHours(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '';
  const hrs = seconds / 3600;
  if (hrs < 1) return `${Math.max(1, Math.round(seconds / 60))}m`;
  if (hrs >= 10) return `${Math.round(hrs)}h`;
  return `${hrs.toFixed(1)}h`;
}

function formatSlotTooltip(slot: CalendarSlot): string {
  const recCount = slot.data?.session_count ?? 0;
  const skipCount = slot.data?.danmaku_only_count ?? 0;
  const recDur = Math.max(0, slot.data?.duration_sec ?? 0);
  const liveDur = resolveDayLiveSec(slot.data);
  if (slot.isFuture && recCount <= 0 && skipCount <= 0) {
    return `${slot.dateKey} · 尚未到達`;
  }
  if (!slot.data || (recCount <= 0 && skipCount <= 0)) {
    return `${slot.dateKey} · 未開播`;
  }
  const parts = [slot.dateKey];
  if (recCount > 0 && skipCount > 0) {
    parts.push(`錄播 ${recCount} 場 · 跳過 ${skipCount} 場`);
  } else if (recCount > 0) {
    parts.push(`${recCount} 場錄播`);
  } else {
    parts.push(`跳過錄製 ${skipCount} 場（僅留彈幕）`);
  }

  if (liveDur > 0) {
    if (recCount > 0 && liveDur - recDur >= 60) {
      parts.push(`開播 ${formatDayDuration(liveDur)}（實錄 ${formatDayDuration(recDur)}）`);
    } else {
      parts.push(`開播 ${formatDayDuration(liveDur)}`);
    }
  }
  if (slot.data.danmu_count > 0) {
    parts.push(`${slot.data.danmu_count.toLocaleString()} 條彈幕`);
  }
  return parts.join(' · ');
}

export function StreamerCalendarHeatmap({
  calendar,
}: StreamerCalendarHeatmapProps) {
  const [hoveredSlot, setHoveredSlot] = useState<CalendarSlot | null>(null);
  const [selectedSlot, setSelectedSlot] = useState<CalendarSlot | null>(null);

  const {
    byDate,
    months12,
    monthIndexByKey,
    defaultMonthKey,
    currentMonthKey,
    todayKey,
    totalLiveDays12,
    totalLiveSec12,
    rangeLabel,
  } = useMemo(() => {
    const map = new Map<string, StreamerCalendarDay>();
    for (const day of calendar) {
      if (day?.date) {
        map.set(day.date, day);
      }
    }

    const now = new Date();
    const todayY = now.getFullYear();
    const todayM = now.getMonth() + 1;
    const todayD = now.getDate();
    const tKey = toDateKey(todayY, todayM, todayD);
    const curMKey = toMonthKey(todayY, todayM);

    // Build trailing 12 calendar months ending with current month
    const list: MonthSummary[] = [];
    const idxMap = new Map<string, number>();
    let sumLiveDays = 0;
    let sumLiveSec = 0;

    for (let offset = 11; offset >= 0; offset--) {
      const d = new Date(todayY, todayM - 1 - offset, 1);
      const y = d.getFullYear();
      const m = d.getMonth() + 1;
      const key = toMonthKey(y, m);
      const daysInMonth = new Date(y, m, 0).getDate();

      let liveDays = 0;
      let recDays = 0;
      let skipOnlyDays = 0;
      let liveSec = 0;
      let recSec = 0;
      let maxDay: MonthSummary['maxDay'] = null;

      for (let day = 1; day <= daysInMonth; day++) {
        const dk = toDateKey(y, m, day);
        const item = map.get(dk);
        if (!item) continue;
        const rCnt = item.session_count ?? 0;
        const sCnt = item.danmaku_only_count ?? 0;
        if (rCnt <= 0 && sCnt <= 0) continue;

        const dLive = resolveDayLiveSec(item);
        const dRec = rCnt > 0 ? Math.max(0, item.duration_sec ?? 0) : 0;
        liveDays += 1;
        liveSec += dLive;
        if (rCnt > 0) {
          recDays += 1;
          recSec += dRec;
        } else {
          skipOnlyDays += 1;
        }
        if (!maxDay || dLive > maxDay.liveSec) {
          maxDay = {
            dateKey: dk,
            shortDate: `${m}/${day}`,
            liveSec: dLive,
            sessions: rCnt + sCnt,
            skippedOnly: rCnt === 0,
          };
        }
      }

      sumLiveDays += liveDays;
      sumLiveSec += liveSec;
      idxMap.set(key, list.length);
      list.push({
        key,
        year: y,
        month: m,
        shortLabel: `${m}月`,
        fullLabel: `${y} 年 ${m} 月`,
        liveDays,
        recDays,
        skipOnlyDays,
        liveSec,
        recSec,
        maxDay,
      });
    }

    // Default to current month if it has any live activity; otherwise open the latest active month
    let defKey = curMKey;
    const curSummary = list[list.length - 1];
    if (curSummary && curSummary.liveDays === 0) {
      for (let i = list.length - 2; i >= 0; i--) {
        if (list[i].liveDays > 0) {
          defKey = list[i].key;
          break;
        }
      }
    }

    const first = list[0];
    const last = list[list.length - 1];
    const range =
      first && last
        ? `${first.year}/${String(first.month).padStart(2, '0')} – ${last.year}/${String(last.month).padStart(2, '0')}`
        : '';

    return {
      byDate: map,
      months12: list,
      monthIndexByKey: idxMap,
      defaultMonthKey: defKey,
      currentMonthKey: curMKey,
      todayKey: tKey,
      totalLiveDays12: sumLiveDays,
      totalLiveSec12: sumLiveSec,
      rangeLabel: range,
    };
  }, [calendar]);

  const [activeMonthKey, setActiveMonthKey] = useState<string>(defaultMonthKey);

  useEffect(() => {
    setActiveMonthKey(defaultMonthKey);
    setHoveredSlot(null);
    setSelectedSlot(null);
  }, [calendar, defaultMonthKey]);

  const activeMonthIdx = monthIndexByKey.get(activeMonthKey) ?? months12.length - 1;
  const activeMonth = months12[activeMonthIdx] ?? months12[months12.length - 1];

  const { slots, monthMaxBarSec } = useMemo(() => {
    if (!activeMonth) return { slots: [] as CalendarSlot[], monthMaxBarSec: 4 * 3600 };
    const { year, month } = activeMonth;
    const firstDow = new Date(year, month - 1, 1).getDay(); // 0=Sun..6=Sat
    const daysInMonth = new Date(year, month, 0).getDate();
    const totalCells = Math.ceil((firstDow + daysInMonth) / 7) * 7;

    const prevMonthDate = new Date(year, month - 2, 1);
    const prevY = prevMonthDate.getFullYear();
    const prevM = prevMonthDate.getMonth() + 1;
    const prevDays = new Date(prevY, prevM, 0).getDate();

    const nextMonthDate = new Date(year, month, 1);
    const nextY = nextMonthDate.getFullYear();
    const nextM = nextMonthDate.getMonth() + 1;

    const built: CalendarSlot[] = [];
    let maxDur = 0;

    for (let i = 0; i < totalCells; i++) {
      let y = year;
      let m = month;
      let d = i - firstDow + 1;
      let inMonth = true;
      if (d <= 0) {
        inMonth = false;
        y = prevY;
        m = prevM;
        d = prevDays + d;
      } else if (d > daysInMonth) {
        inMonth = false;
        y = nextY;
        m = nextM;
        d = d - daysInMonth;
      }
      const dk = toDateKey(y, m, d);
      const data = byDate.get(dk) ?? null;
      const dayLive = resolveDayLiveSec(data);
      if (inMonth && dayLive > maxDur) {
        maxDur = dayLive;
      }
      built.push({
        dateKey: dk,
        year: y,
        month: m,
        day: d,
        inMonth,
        isToday: dk === todayKey,
        isFuture: dk > todayKey,
        data,
      });
    }

    // Floor at 4 hours so a single brief stream in a quiet month does not visually fill 100%
    return { slots: built, monthMaxBarSec: Math.max(maxDur, 4 * 3600) };
  }, [activeMonth, byDate, todayKey]);

  const maxMonthSec = useMemo(() => {
    let m = 0;
    for (const item of months12) {
      if (item.liveSec > m) m = item.liveSec;
    }
    return Math.max(m, 3600);
  }, [months12]);

  const switchToMonth = (key: string) => {
    if (!monthIndexByKey.has(key)) return;
    setActiveMonthKey(key);
    setHoveredSlot(null);
    setSelectedSlot(null);
  };

  const canGoPrev = activeMonthIdx > 0;
  const canGoNext = activeMonthIdx < months12.length - 1;
  const isViewingCurrent = activeMonth?.key === currentMonthKey;

  const avgLiveSec =
    activeMonth && activeMonth.liveDays > 0 ? activeMonth.liveSec / activeMonth.liveDays : 0;

  const activeSlot = hoveredSlot ?? selectedSlot;
  const footerSummary = activeSlot
    ? formatSlotTooltip(activeSlot)
    : '移至或點擊任一日期格可查看當日開播、實錄時長與彈幕數';

  const totalLiveHoursLabel =
    totalLiveSec12 > 0 ? `（${(totalLiveSec12 / 3600).toFixed(1)} 小時）` : '';

  return (
    <section
      aria-label="主播開播月曆"
      className="rounded-lg border px-4 py-3"
      style={{
        background: 'var(--bg-surface)',
        borderColor: 'var(--border-subtle)',
        boxShadow: 'var(--shadow-card)',
      }}
    >
      {/* Compact single-row header */}
      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
          主播開播月曆
        </h2>
        <div
          className="font-mono-num flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs"
          style={{ color: 'var(--text-secondary)' }}
        >
          <span style={{ color: 'var(--text-muted)' }}>{rangeLabel}</span>
          <span aria-hidden="true" style={{ color: 'var(--border-strong)' }}>·</span>
          <span className="font-medium">
            近 12 個月共開播 {totalLiveDays12} 天{totalLiveHoursLabel}
          </span>
        </div>
      </div>

      {/* Main 2-column split: left compact monthly calendar, right 12-month linked rail + KPIs */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[1.42fr_1fr]">
        {/* Left: Single-month calendar */}
        <div
          className="flex flex-col gap-1.5 rounded-lg border p-2.5"
          style={{
            background: 'var(--cal-panel)',
            borderColor: 'var(--cal-cell-border)',
          }}
          onMouseLeave={() => setHoveredSlot(null)}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className="text-xs font-bold"
                style={{ color: 'var(--text-primary)' }}
              >
                {activeMonth?.fullLabel}
              </span>
              {activeMonth && (
                <span
                  className="font-mono-num rounded-full border px-2 py-0.5 text-[11px] leading-none"
                  style={{
                    background: 'var(--bg-surface)',
                    borderColor: 'var(--border-subtle)',
                    color: 'var(--text-secondary)',
                  }}
                  title={
                    activeMonth.liveSec - activeMonth.recSec >= 60
                      ? `本月開播 ${(activeMonth.liveSec / 3600).toFixed(1)}h，實際錄製 ${(activeMonth.recSec / 3600).toFixed(1)}h`
                      : undefined
                  }
                >
                  {activeMonth.liveDays > 0
                    ? `${activeMonth.liveDays} 天開播 · ${(activeMonth.liveSec / 3600).toFixed(1)}h`
                    : '本月未開播'}
                </span>
              )}
            </div>

            <div className="flex items-center gap-1">
              {!isViewingCurrent && (
                <button
                  type="button"
                  onClick={() => switchToMonth(currentMonthKey)}
                  className="cursor-pointer rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors hover:opacity-90"
                  style={{
                    background: 'var(--bg-surface)',
                    borderColor: 'var(--border-subtle)',
                    color: 'var(--text-secondary)',
                  }}
                >
                  回本月
                </button>
              )}
              <button
                type="button"
                aria-label="上一個月"
                disabled={!canGoPrev}
                onClick={() => canGoPrev && switchToMonth(months12[activeMonthIdx - 1].key)}
                className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-md border transition-colors disabled:cursor-not-allowed disabled:opacity-35"
                style={{
                  background: 'var(--bg-surface)',
                  borderColor: 'var(--border-subtle)',
                  color: 'var(--text-secondary)',
                }}
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                aria-label="下一個月"
                disabled={!canGoNext}
                onClick={() => canGoNext && switchToMonth(months12[activeMonthIdx + 1].key)}
                className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-md border transition-colors disabled:cursor-not-allowed disabled:opacity-35"
                style={{
                  background: 'var(--bg-surface)',
                  borderColor: 'var(--border-subtle)',
                  color: 'var(--text-secondary)',
                }}
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {/* Weekday header */}
          <div className="grid grid-cols-7 gap-1 text-center select-none">
            {WEEKDAY_HEADERS.map((wd) => (
              <span
                key={wd}
                className="text-[10.5px] leading-tight font-medium"
                style={{ color: 'var(--text-muted)' }}
              >
                {wd}
              </span>
            ))}
          </div>

          {/* Compact single-row day cells (desktop: day left + live duration right) */}
          <div className="grid grid-cols-7 gap-1">
            {slots.map((slot) => {
              const recCount = slot.data?.session_count ?? 0;
              const skipCount = slot.data?.danmaku_only_count ?? 0;
              const recDur = Math.max(0, slot.data?.duration_sec ?? 0);
              const liveDur = resolveDayLiveSec(slot.data);
              const isRecorded = slot.inMonth && recCount > 0;
              const isSkippedOnly = slot.inMonth && recCount === 0 && skipCount > 0;
              const hasLive = isRecorded || isSkippedOnly;
              const hasUnrecTail = isRecorded && liveDur - recDur >= 60;
              const isSelected = selectedSlot?.dateKey === slot.dateKey;
              const outsideTargetMonth = toMonthKey(slot.year, slot.month);
              const canJumpOutside = !slot.inMonth && monthIndexByKey.has(outsideTargetMonth);
              const tooltip = formatSlotTooltip(slot);

              let cellBg = 'var(--cal-cell-bg)';
              let cellBorder = 'var(--cal-cell-border)';
              if (!slot.inMonth) {
                cellBg = 'transparent';
                cellBorder = 'transparent';
              } else if (isRecorded) {
                const lv = Math.max(1, durationLevel(liveDur));
                cellBg = REC_BG_BY_LEVEL[lv];
                cellBorder = 'var(--cal-rec-border)';
              } else if (isSkippedOnly) {
                cellBg = 'var(--cal-skip-bg)';
                cellBorder = 'var(--cal-skip-border)';
              }

              const totalBarPct = hasLive
                ? Math.max(16, Math.min(100, Math.round((liveDur / monthMaxBarSec) * 100)))
                : 0;
              const recRatioPct =
                isRecorded && liveDur > 0
                  ? Math.max(0, Math.min(100, Math.round((recDur / liveDur) * 100)))
                  : 0;

              return (
                <button
                  key={slot.dateKey}
                  type="button"
                  title={tooltip}
                  aria-label={tooltip}
                  onMouseEnter={() => slot.inMonth && setHoveredSlot(slot)}
                  onFocus={() => slot.inMonth && setHoveredSlot(slot)}
                  onClick={() => {
                    if (!slot.inMonth) {
                      if (canJumpOutside) switchToMonth(outsideTargetMonth);
                      return;
                    }
                    setSelectedSlot((prev) =>
                      prev?.dateKey === slot.dateKey ? null : slot
                    );
                  }}
                  className="relative flex h-[34px] flex-col justify-between overflow-hidden rounded-[5px] border px-1.5 py-1 text-left transition-all duration-100 sm:h-[29px] sm:flex-row sm:items-center sm:justify-between sm:py-0"
                  style={{
                    background: cellBg,
                    borderColor: isSelected ? 'var(--text-primary)' : cellBorder,
                    boxShadow: isSelected ? '0 0 0 1px var(--text-primary)' : undefined,
                    opacity: !slot.inMonth ? 0.3 : slot.isFuture && !hasLive ? 0.45 : 1,
                    cursor: slot.inMonth || canJumpOutside ? 'pointer' : 'default',
                  }}
                >
                  <div className="flex items-center gap-1">
                    <span
                      className="font-mono-num text-[11px] leading-none"
                      style={{
                        color:
                          hasLive || slot.isToday
                            ? 'var(--text-primary)'
                            : 'var(--text-muted)',
                        fontWeight: hasLive || slot.isToday ? 600 : 500,
                      }}
                    >
                      {slot.inMonth
                        ? slot.day
                        : slot.day === 1
                          ? `${slot.month}/1`
                          : slot.day}
                    </span>

                    {slot.isToday && (
                      <span
                        aria-label="今天"
                        className="inline-block h-1.5 w-1.5 shrink-0 rounded-full"
                        style={{ background: 'var(--text-primary)' }}
                      />
                    )}
                    {(hasUnrecTail || (isRecorded && skipCount > 0)) && (
                      <span
                        aria-hidden="true"
                        className="inline-block h-1.5 w-1.5 shrink-0 rounded-full"
                        style={{ background: 'var(--info)' }}
                      />
                    )}
                  </div>

                  {isRecorded && (
                    <span
                      className="font-mono-num truncate text-[10.5px] leading-none font-semibold"
                      style={{ color: 'var(--cal-rec-text)' }}
                    >
                      {formatShortDuration(liveDur)}
                    </span>
                  )}

                  {isSkippedOnly && (
                    <span
                      className="font-mono-num truncate text-[10.5px] leading-none font-semibold"
                      style={{ color: 'var(--cal-skip-text)' }}
                    >
                      {liveDur > 0 ? formatShortDuration(liveDur) : '跳過'}
                    </span>
                  )}

                  {totalBarPct > 0 && (
                    <span
                      aria-hidden="true"
                      className="pointer-events-none absolute inset-x-0 bottom-0 h-[2px]"
                      style={{
                        background: isRecorded
                          ? 'rgba(34, 197, 94, 0.16)'
                          : 'rgba(56, 189, 248, 0.22)',
                      }}
                    >
                      <span
                        className="flex h-full overflow-hidden rounded-tr-xs"
                        style={{ width: `${totalBarPct}%` }}
                      >
                        {isRecorded ? (
                          <>
                            <span
                              className="block h-full"
                              style={{
                                width: `${hasUnrecTail ? recRatioPct : 100}%`,
                                background: 'var(--cal-rec-bar)',
                              }}
                            />
                            {hasUnrecTail && (
                              <span
                                className="block h-full flex-1"
                                style={{ background: 'var(--info)' }}
                              />
                            )}
                          </>
                        ) : (
                          <span
                            className="block h-full w-full"
                            style={{ background: 'var(--info)' }}
                          />
                        )}
                      </span>
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>

        {/* Right: Compact 12-month live bar rail (stacked recorded + skipped) + inline month KPIs */}
        <div className="flex flex-col gap-2">
          <div
            className="flex flex-1 flex-col justify-between rounded-lg border p-2.5"
            style={{
              background: 'var(--cal-panel)',
              borderColor: 'var(--cal-cell-border)',
            }}
          >
            <div className="mb-1 flex items-center justify-between gap-2">
              <span
                className="text-xs font-semibold"
                style={{ color: 'var(--text-secondary)' }}
              >
                近 12 個月開播時長（點擊切月）
              </span>
              <span
                className="font-mono-num text-[10.5px]"
                style={{ color: 'var(--text-muted)' }}
              >
                單位：小時
              </span>
            </div>

            <div className="grid h-[94px] grid-cols-12 items-end gap-1 pt-1 sm:gap-1.5">
              {months12.map((m) => {
                const isActive = m.key === activeMonth?.key;
                const hasLive = m.liveDays > 0;
                const hasDuration = m.liveSec > 0;
                const unrecSec = Math.max(0, m.liveSec - m.recSec);
                const totalH = hasDuration
                  ? Math.max(10, Math.round((m.liveSec / maxMonthSec) * 56))
                  : hasLive
                    ? 10
                    : 4;
                const recPct = hasDuration
                  ? Math.max(0, Math.min(100, Math.round((m.recSec / m.liveSec) * 100)))
                  : hasLive && m.recDays > 0
                    ? 100
                    : 0;
                const unrecPct = hasLive ? 100 - recPct : 0;
                const topText = hasDuration
                  ? formatCompactMonthHours(m.liveSec)
                  : hasLive
                    ? '0m'
                    : '';
                const recPart =
                  unrecSec >= 60
                    ? `（實錄 ${(m.recSec / 3600).toFixed(1)}h）`
                    : '';
                const btnTitle = hasLive
                  ? `${m.fullLabel} · ${m.liveDays} 天開播 · ${(m.liveSec / 3600).toFixed(1)} 小時${recPart}`
                  : `${m.fullLabel} · 未開播`;

                return (
                  <button
                    key={m.key}
                    type="button"
                    title={btnTitle}
                    aria-label={btnTitle}
                    aria-pressed={isActive}
                    onClick={() => switchToMonth(m.key)}
                    className="group flex h-full cursor-pointer flex-col items-center justify-end gap-1 rounded px-0.5 py-0.5 transition-colors hover:bg-[var(--bg-hover)]"
                  >
                    <span
                      className="font-mono-num min-h-[11px] text-[9.5px] leading-none"
                      style={{
                        color: isActive
                          ? 'var(--text-primary)'
                          : m.recDays === 0 && hasLive
                            ? 'var(--cal-skip-text)'
                            : 'var(--text-secondary)',
                        fontWeight: isActive ? 600 : 400,
                      }}
                    >
                      {topText}
                    </span>

                    <div className="flex w-full flex-1 items-end justify-center">
                      {hasLive ? (
                        <span
                          className="flex w-full max-w-[15px] flex-col justify-end overflow-hidden rounded-t-[3px] rounded-b-[1.5px] transition-all duration-150 group-hover:brightness-110"
                          style={{
                            height: `${totalH}px`,
                            boxShadow: isActive
                              ? '0 0 0 1px var(--text-primary)'
                              : undefined,
                          }}
                        >
                          {unrecPct > 0 && (
                            <span
                              className="block w-full"
                              style={{
                                height: `${unrecPct}%`,
                                background: 'var(--info)',
                                opacity: isActive ? 1 : 0.72,
                              }}
                            />
                          )}
                          {recPct > 0 && (
                            <span
                              className="block w-full"
                              style={{
                                height: `${recPct}%`,
                                background: isActive
                                  ? 'var(--cal-rec-bar)'
                                  : 'var(--cal-bar-active)',
                              }}
                            />
                          )}
                        </span>
                      ) : (
                        <span
                          className="block w-full max-w-[15px] rounded-t-[3px] rounded-b-[1.5px]"
                          style={{
                            height: '4px',
                            background: 'var(--cal-bar-idle)',
                            boxShadow: isActive
                              ? '0 0 0 1px var(--text-primary)'
                              : undefined,
                          }}
                        />
                      )}
                    </div>

                    <span
                      className="text-[10px] leading-none whitespace-nowrap"
                      style={{
                        color: isActive ? 'var(--text-primary)' : 'var(--text-muted)',
                        fontWeight: isActive ? 700 : 400,
                      }}
                    >
                      {m.shortLabel}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Compact active month summary strips */}
          <div className="grid grid-cols-2 gap-2">
            <div
              className="flex items-baseline justify-between gap-2 rounded-lg border px-2.5 py-2"
              style={{
                background: 'var(--cal-panel)',
                borderColor: 'var(--cal-cell-border)',
              }}
            >
              <div className="min-w-0">
                <div className="text-[11px] leading-tight" style={{ color: 'var(--text-muted)' }}>
                  {activeMonth?.shortLabel}日均開播
                </div>
                <div className="mt-0.5 truncate text-[10px]" style={{ color: 'var(--text-muted)' }}>
                  {activeMonth && activeMonth.liveDays > 0
                    ? `開播 ${activeMonth.liveDays} 天`
                    : '本月未開播'}
                </div>
              </div>
              <div
                className="font-mono-num shrink-0 text-sm font-bold"
                style={{ color: 'var(--text-primary)' }}
              >
                {avgLiveSec > 0 ? formatShortDuration(avgLiveSec) : '—'}
              </div>
            </div>

            <div
              className="flex items-baseline justify-between gap-2 rounded-lg border px-2.5 py-2"
              style={{
                background: 'var(--cal-panel)',
                borderColor: 'var(--cal-cell-border)',
              }}
            >
              <div className="min-w-0">
                <div className="text-[11px] leading-tight" style={{ color: 'var(--text-muted)' }}>
                  {activeMonth?.shortLabel}單日最長
                </div>
                <div className="mt-0.5 truncate text-[10px]" style={{ color: 'var(--text-muted)' }}>
                  {activeMonth?.maxDay
                    ? `${activeMonth.maxDay.shortDate} · ${activeMonth.maxDay.sessions} 場${activeMonth.maxDay.skippedOnly ? '（跳過）' : ''}`
                    : '尚無資料'}
                </div>
              </div>
              <div
                className="font-mono-num shrink-0 text-sm font-bold"
                style={{ color: 'var(--text-primary)' }}
              >
                {activeMonth?.maxDay ? formatShortDuration(activeMonth.maxDay.liveSec) : '—'}
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Compact footer readout + legend */}
      <div
        className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t pt-2 text-xs"
        style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
      >
        <span
          className="font-mono-num"
          style={{ color: activeSlot ? 'var(--text-primary)' : 'var(--text-muted)' }}
        >
          {footerSummary}
        </span>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] select-none">
          <span className="flex items-center gap-1.5">
            <span
              className="inline-block h-2.5 w-2.5 rounded-[2px]"
              style={{ background: 'var(--cal-rec-bar)' }}
            />
            <span>已錄製</span>
          </span>
          <span className="flex items-center gap-1.5" title="跳過錄製或中途停錄未錄影之開播時段">
            <span
              className="inline-block h-2.5 w-2.5 rounded-[2px]"
              style={{ background: 'var(--info)' }}
            />
            <span>跳過／未錄時段</span>
          </span>
          <span className="flex items-center gap-1.5">
            <span
              className="inline-block h-2.5 w-2.5 rounded-[2px] border"
              style={{
                background: 'var(--cal-cell-bg)',
                borderColor: 'var(--border-subtle)',
              }}
            />
            <span>休播</span>
          </span>
        </div>
      </div>
    </section>
  );
}
