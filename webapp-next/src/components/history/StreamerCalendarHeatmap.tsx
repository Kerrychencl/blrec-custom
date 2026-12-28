import { useEffect, useMemo, useRef, useState } from 'react';
import type { StreamerCalendarDay } from '../../types/api';

interface StreamerCalendarHeatmapProps {
  calendar: StreamerCalendarDay[];
  activeDays365: number;
}

interface GridCell {
  dateKey: string;
  isFuture: boolean;
  data: StreamerCalendarDay | null;
}

const WEEKDAY_LABELS: ReadonlyArray<{ row: number; label: string }> = [
  { row: 1, label: '一' },
  { row: 3, label: '三' },
  { row: 5, label: '五' },
];

const LEVEL_COLORS: ReadonlyArray<string> = [
  'var(--heat-0)',
  'var(--heat-1)',
  'var(--heat-2)',
  'var(--heat-3)',
  'var(--heat-4)',
];

const LEVEL_TITLES: ReadonlyArray<string> = [
  '無錄播',
  '未滿 1 小時',
  '1 至 2 小時',
  '2 至 4 小時',
  '4 小時以上',
];

function toLocalDateKey(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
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

function formatCellTooltip(cell: GridCell): string {
  const recCount = cell.data?.session_count ?? 0;
  const skipCount = cell.data?.danmaku_only_count ?? 0;
  const skipDur = cell.data?.danmaku_only_duration_sec ?? 0;
  if (!cell.data || (recCount <= 0 && skipCount <= 0)) {
    return `${cell.dateKey} · 無錄播紀錄`;
  }
  const parts = [cell.dateKey];
  if (recCount > 0) {
    parts.push(`${recCount} 場錄播`);
    parts.push(`時長 ${formatDayDuration(cell.data.duration_sec)}`);
  }
  if (skipCount > 0) {
    parts.push(`跳過錄製 ${skipCount} 場（僅留彈幕）`);
    if (recCount === 0 && skipDur > 0) {
      parts.push(`時長 ${formatDayDuration(skipDur)}`);
    }
  }
  if (cell.data.danmu_count > 0) {
    parts.push(`${cell.data.danmu_count.toLocaleString()} 條彈幕`);
  }
  return parts.join(' · ');
}

export function StreamerCalendarHeatmap({
  calendar,
  activeDays365,
}: StreamerCalendarHeatmapProps) {
  const scrollerRef = useRef<HTMLDivElement>(null);
  const [hoveredCell, setHoveredCell] = useState<GridCell | null>(null);
  const [selectedCell, setSelectedCell] = useState<GridCell | null>(null);

  useEffect(() => {
    setHoveredCell(null);
    setSelectedCell(null);
    const scrollToLatest = () => {
      const el = scrollerRef.current;
      if (el && el.scrollWidth > el.clientWidth) {
        el.scrollLeft = el.scrollWidth - el.clientWidth;
      }
    };
    scrollToLatest();
    const rafId = window.requestAnimationFrame(scrollToLatest);
    const timerId = window.setTimeout(scrollToLatest, 80);
    return () => {
      window.cancelAnimationFrame(rafId);
      window.clearTimeout(timerId);
    };
  }, [calendar]);

  const { weeks, monthMarkers } = useMemo(() => {
    const byDate = new Map<string, StreamerCalendarDay>();
    for (const day of calendar) {
      if (day?.date) {
        byDate.set(day.date, day);
      }
    }

    const today = new Date();
    today.setHours(0, 0, 0, 0);

    // Align to Sunday of the week 51 weeks ago (52 full columns covering ~365 days)
    const endSundayOffset = today.getDay(); // 0 = Sun .. 6 = Sat
    const totalWeeks = 52;
    const startDate = new Date(today);
    startDate.setDate(today.getDate() - endSundayOffset - (totalWeeks - 1) * 7);

    const builtWeeks: GridCell[][] = [];
    const markers: Array<{ col: number; label: string }> = [];
    let lastLabeledMonth = -1;
    let lastMarkerCol = -4;

    for (let w = 0; w < totalWeeks; w++) {
      const colCells: GridCell[] = [];
      let monthForCol: number | null = null;

      for (let dow = 0; dow < 7; dow++) {
        const d = new Date(startDate);
        d.setDate(startDate.getDate() + w * 7 + dow);
        const isFuture = d.getTime() > today.getTime();
        const dateKey = toLocalDateKey(d);
        const data = !isFuture ? (byDate.get(dateKey) ?? null) : null;
        colCells.push({ dateKey, isFuture, data });

        if (!isFuture && monthForCol === null && (d.getDate() <= 7 || (w === 0 && dow === 0))) {
          monthForCol = d.getMonth();
        }
      }

      if (monthForCol !== null && monthForCol !== lastLabeledMonth && w - lastMarkerCol >= 3) {
        markers.push({ col: w, label: `${monthForCol + 1}月` });
        lastLabeledMonth = monthForCol;
        lastMarkerCol = w;
      }

      builtWeeks.push(colCells);
    }

    return { weeks: builtWeeks, monthMarkers: markers };
  }, [calendar]);

  const activeCell = hoveredCell ?? selectedCell;
  const hoverSummary = activeCell
    ? formatCellTooltip(activeCell)
    : '移至或點擊任一日期方格可查看當日錄播統計';

  return (
    <section
      aria-label="近一年錄製日曆熱力圖"
      className="rounded-lg border p-4"
      style={{
        background: 'var(--bg-surface)',
        borderColor: 'var(--border-subtle)',
        boxShadow: 'var(--shadow-card)',
      }}
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
            錄製日曆（近 52 週開播頻率）
          </h2>
          <p className="mt-0.5 text-xs" style={{ color: 'var(--text-muted)' }}>
            純總覽熱力圖，移至或點擊日期方格可預覽當日場次、時長與彈幕數
          </p>
        </div>
        <span
          className="font-mono-num text-xs font-medium"
          style={{ color: 'var(--text-secondary)' }}
        >
          近一年共錄製 {activeDays365} 天
        </span>
      </div>

      <div ref={scrollerRef} className="scroller overflow-x-auto pb-1">
        <div className="inline-flex flex-col gap-1">
          {/* Month labels aligned to week columns */}
          <div className="flex items-end pl-[22px]">
            <div
              className="relative h-4"
              style={{ width: `${weeks.length * 15 - 3}px` }}
            >
              {monthMarkers.map((m) => (
                <span
                  key={`${m.col}-${m.label}`}
                  className="absolute bottom-0 text-[11px] leading-none whitespace-nowrap select-none"
                  style={{
                    left: `${m.col * 15}px`,
                    color: 'var(--text-muted)',
                  }}
                >
                  {m.label}
                </span>
              ))}
            </div>
          </div>

          {/* Weekday axis + 52-week cell grid */}
          <div className="flex items-start gap-1.5">
            <div
              className="relative w-4 shrink-0 select-none"
              style={{ height: `${7 * 15 - 3}px` }}
              aria-hidden="true"
            >
              {WEEKDAY_LABELS.map((w) => (
                <span
                  key={w.row}
                  className="absolute right-0 text-[10px] leading-[12px]"
                  style={{
                    top: `${w.row * 15}px`,
                    color: 'var(--text-muted)',
                  }}
                >
                  {w.label}
                </span>
              ))}
            </div>

            <div
              className="flex gap-[3px]"
              onMouseLeave={() => setHoveredCell(null)}
            >
              {weeks.map((week, wIdx) => (
                <div key={wIdx} className="flex flex-col gap-[3px]">
                  {week.map((cell) => {
                    if (cell.isFuture) {
                      return (
                        <div
                          key={cell.dateKey}
                          className="h-3 w-3 cursor-default rounded-[2px]"
                          style={{ background: 'transparent' }}
                        />
                      );
                    }
                    const recCount = cell.data?.session_count ?? 0;
                    const skipCount = cell.data?.danmaku_only_count ?? 0;
                    const lv = Math.max(0, Math.min(4, cell.data?.level ?? 0));
                    const cellBg =
                      recCount === 0 && skipCount > 0
                        ? 'var(--warn)'
                        : recCount > 0
                          ? LEVEL_COLORS[lv]
                          : LEVEL_COLORS[0];
                    const isActive = activeCell?.dateKey === cell.dateKey;
                    const tooltip = formatCellTooltip(cell);
                    return (
                      <div
                        key={cell.dateKey}
                        title={tooltip}
                        onMouseEnter={() => setHoveredCell(cell)}
                        onClick={() =>
                          setSelectedCell((prev) =>
                            prev?.dateKey === cell.dateKey ? null : cell
                          )
                        }
                        className="h-3 w-3 cursor-pointer rounded-[2px] transition-opacity"
                        style={{
                          background: cellBg,
                          outline: isActive ? '1.5px solid var(--text-primary)' : undefined,
                          outlineOffset: isActive ? '1px' : undefined,
                        }}
                      />
                    );
                  })}
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Hover readout + 5-level legend */}
      <div
        className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t pt-2.5 text-xs"
        style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
      >
        <span
          className="font-mono-num"
          style={{ color: activeCell ? 'var(--text-primary)' : 'var(--text-muted)' }}
        >
          {hoverSummary}
        </span>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 select-none">
          <span className="text-[11px] opacity-70 md:hidden">可左右滑動檢視近 52 週</span>
          <div className="flex items-center gap-1.5" title="僅留內部彈幕，未錄製影片">
            <span
              title="僅留內部彈幕，未錄製影片"
              className="inline-block h-3 w-3 rounded-[2px]"
              style={{ background: 'var(--warn)' }}
            />
            <span>跳過錄製</span>
          </div>
          <div className="flex items-center gap-1.5">
            <span>無錄播</span>
            {LEVEL_COLORS.map((color, idx) => (
              <span
                key={idx}
                title={LEVEL_TITLES[idx]}
                className="inline-block h-3 w-3 rounded-[2px]"
                style={{ background: color }}
              />
            ))}
            <span>4h+</span>
          </div>
        </div>
      </div>
    </section>
  );
}
