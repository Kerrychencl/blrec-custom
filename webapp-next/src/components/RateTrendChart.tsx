import { useEffect, useMemo, useRef, useState } from 'react';
import { formatRate, formatTimestamp } from '../lib/format';
import type { RateMetricPoint } from '../types/api';

export interface RateTrendChartProps {
  points: RateMetricPoint[];
  loading?: boolean;
  startTs?: number;
  endTs?: number;
  interruptedAt?: number | null;
  emptyText?: string;
}

const CHART_HEIGHT = 260;
// Padding adapts dynamically for compact mobile widths inside RateTrendChart

function computeNiceMax(rawMax: number): number {
  if (!Number.isFinite(rawMax) || rawMax <= 0) {
    return 1024 * 100; // 100 KB/s fallback scale
  }
  const unit = rawMax >= 1024 ** 2 ? 1024 ** 2 : rawMax >= 1024 ? 1024 : 1;
  const scaled = rawMax / unit;
  const exp = Math.floor(Math.log10(scaled));
  const base = 10 ** exp;
  const normalized = scaled / base;
  const steps = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];
  const nice = steps.find((s) => s >= normalized) ?? 10;
  return nice * base * unit;
}

function formatAxisTime(epochSeconds: number, spanSec: number): string {
  const d = new Date(epochSeconds * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  if (spanSec <= 86400) {
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }
  return `${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function formatResolutionLabel(resolution: number): string {
  if (resolution <= 5) return '5 秒原始';
  if (resolution <= 60) return '1 分鐘降頻';
  return '5 分鐘降頻';
}

export function RateTrendChart({
  points,
  loading = false,
  startTs,
  endTs,
  interruptedAt,
  emptyText = '此區間暫無速率紀錄。',
}: RateTrendChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const [width, setWidth] = useState(760);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const isCompact = width < 440;
  const PAD = useMemo(
    () => ({
      top: 26,
      right: isCompact ? 12 : 20,
      bottom: 32,
      left: isCompact ? 58 : 78,
    }),
    [isCompact]
  );
  const axisFontSize = isCompact ? 10 : 12;

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const update = () => {
      const w = el.clientWidth;
      if (w > 0) setWidth(Math.max(240, Math.floor(w)));
    };
    update();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const sorted = useMemo(() => {
    if (points.length <= 1) return points;
    return [...points].sort((a, b) => a.ts - b.ts);
  }, [points]);

  useEffect(() => {
    setHoverIdx(null);
  }, [sorted]);

  const innerW = Math.max(120, width - PAD.left - PAD.right);
  const innerH = CHART_HEIGHT - PAD.top - PAD.bottom;

  const { minTs, maxTs, niceMax } = useMemo(() => {
    let rawMax = 0;
    for (const p of sorted) {
      if (p.dl_rate > rawMax) rawMax = p.dl_rate;
      if (p.rec_rate > rawMax) rawMax = p.rec_rate;
    }

    const candidates: number[] = [];
    if (sorted.length > 0) {
      candidates.push(sorted[0].ts, sorted[sorted.length - 1].ts);
    }
    if (startTs != null && Number.isFinite(startTs) && startTs > 0) {
      candidates.push(startTs);
    }
    if (endTs != null && Number.isFinite(endTs) && endTs > 0) {
      candidates.push(endTs);
    }
    if (interruptedAt != null && Number.isFinite(interruptedAt) && interruptedAt > 0) {
      candidates.push(interruptedAt);
    }

    let lo = candidates.length > 0 ? Math.min(...candidates) : 0;
    let hi = candidates.length > 0 ? Math.max(...candidates) : 60;
    if (hi <= lo) {
      lo -= 30;
      hi += 30;
    }

    return {
      minTs: lo,
      maxTs: hi,
      niceMax: computeNiceMax(rawMax),
    };
  }, [sorted, startTs, endTs, interruptedAt]);

  const spanSec = Math.max(1, maxTs - minTs);
  const toX = (ts: number) => PAD.left + ((ts - minTs) / spanSec) * innerW;
  const toY = (rate: number) => {
    const clamped = Math.max(0, Math.min(niceMax, rate));
    return PAD.top + innerH - (clamped / niceMax) * innerH;
  };

  const yTicks = useMemo(() => {
    return [0, 0.25, 0.5, 0.75, 1].map((ratio) => ({
      value: niceMax * ratio,
      y: PAD.top + innerH - innerH * ratio,
    }));
  }, [niceMax, innerH, PAD]);

  const xTicks = useMemo(() => {
    const count = width < 440 ? 3 : width < 520 ? 4 : 6;
    const ticks: Array<{ ts: number; x: number; label: string }> = [];
    for (let i = 0; i < count; i++) {
      const ratio = i / (count - 1);
      const ts = minTs + spanSec * ratio;
      ticks.push({
        ts,
        x: PAD.left + innerW * ratio,
        label: formatAxisTime(ts, spanSec),
      });
    }
    return ticks;
  }, [minTs, spanSec, innerW, width, PAD]);

  const { dlLine, recLine, dlArea, recArea } = useMemo(() => {
    if (sorted.length === 0) {
      return { dlLine: '', recLine: '', dlArea: '', recArea: '' };
    }
    const baseY = PAD.top + innerH;
    const dlCoords = sorted.map((p) => `${toX(p.ts).toFixed(1)},${toY(p.dl_rate).toFixed(1)}`);
    const recCoords = sorted.map((p) => `${toX(p.ts).toFixed(1)},${toY(p.rec_rate).toFixed(1)}`);
    const firstX = toX(sorted[0].ts).toFixed(1);
    const lastX = toX(sorted[sorted.length - 1].ts).toFixed(1);

    const dlPath = `M ${dlCoords.join(' L ')}`;
    const recPath = `M ${recCoords.join(' L ')}`;

    return {
      dlLine: dlPath,
      recLine: recPath,
      dlArea: sorted.length >= 2 ? `${dlPath} L ${lastX},${baseY} L ${firstX},${baseY} Z` : '',
      recArea: sorted.length >= 2 ? `${recPath} L ${lastX},${baseY} L ${firstX},${baseY} Z` : '',
    };
  }, [sorted, minTs, spanSec, innerW, innerH, niceMax, PAD]);

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (sorted.length === 0 || !svgRef.current) return;
    const rect = svgRef.current.getBoundingClientRect();
    const relX = e.clientX - rect.left;
    const clampedX = Math.max(PAD.left, Math.min(PAD.left + innerW, relX));
    const targetTs = minTs + ((clampedX - PAD.left) / innerW) * spanSec;

    let bestIdx = 0;
    let bestDist = Math.abs(sorted[0].ts - targetTs);
    for (let i = 1; i < sorted.length; i++) {
      const dist = Math.abs(sorted[i].ts - targetTs);
      if (dist < bestDist) {
        bestDist = dist;
        bestIdx = i;
      }
    }
    setHoverIdx(bestIdx);
  };

  const handlePointerLeave = () => {
    setHoverIdx(null);
  };

  const hoverPoint = hoverIdx != null ? sorted[hoverIdx] ?? null : null;
  const hoverX = hoverPoint ? toX(hoverPoint.ts) : 0;
  const hoverDlY = hoverPoint ? toY(hoverPoint.dl_rate) : 0;
  const hoverRecY = hoverPoint ? toY(hoverPoint.rec_rate) : 0;

  const hasInterruptedMarker =
    interruptedAt != null && Number.isFinite(interruptedAt) && interruptedAt > 0;
  const interruptedX = hasInterruptedMarker ? toX(interruptedAt) : 0;
  const interruptedAnchor: 'start' | 'middle' | 'end' =
    interruptedX < PAD.left + 44
      ? 'start'
      : interruptedX > PAD.left + innerW - 44
        ? 'end'
        : 'middle';

  const tooltipOnLeft = hoverX > PAD.left + innerW * 0.56;
  const showDlPeak =
    hoverPoint != null &&
    (hoverPoint.resolution > 5 || hoverPoint.sample_count > 1) &&
    hoverPoint.max_dl_rate > hoverPoint.dl_rate * 1.01 + 1;
  const showRecPeak =
    hoverPoint != null &&
    (hoverPoint.resolution > 5 || hoverPoint.sample_count > 1) &&
    hoverPoint.max_rec_rate > hoverPoint.rec_rate * 1.01 + 1;

  return (
    <div className="space-y-2">
      {/* Legend */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-4" style={{ color: 'var(--text-secondary)' }}>
          <span className="inline-flex items-center gap-1.5">
            <span
              className="inline-block h-2.5 w-2.5 rounded-sm"
              style={{ background: 'var(--accent-strong)' }}
            />
            網路下載速率
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              className="inline-block h-2.5 w-2.5 rounded-sm"
              style={{ background: 'var(--ok)' }}
            />
            硬碟寫入速率
          </span>
          {hasInterruptedMarker && (
            <span className="inline-flex items-center gap-1.5" style={{ color: 'var(--danger)' }}>
              <span
                className="inline-block w-3.5 border-t-2 border-dashed"
                style={{ borderColor: 'var(--danger)' }}
              />
              最後存活時間
            </span>
          )}
        </div>
        {sorted.length > 0 && (
          <span className="font-mono-num" style={{ color: 'var(--text-muted)' }}>
            共 {sorted.length} 個取樣點
          </span>
        )}
      </div>

      {/* Chart Area */}
      <div
        ref={containerRef}
        className="relative w-full select-none rounded-md border"
        style={{
          borderColor: 'var(--border-subtle)',
          background: 'var(--bg-canvas)',
          minHeight: CHART_HEIGHT,
        }}
      >
        {loading && sorted.length === 0 ? (
          <div
            className="flex items-center justify-center text-sm"
            style={{ height: CHART_HEIGHT, color: 'var(--text-muted)' }}
          >
            正在載入速率曲線...
          </div>
        ) : sorted.length === 0 ? (
          <div
            className="flex items-center justify-center text-sm"
            style={{ height: CHART_HEIGHT, color: 'var(--text-muted)' }}
          >
            {emptyText}
          </div>
        ) : (
          <>
            <svg
              ref={svgRef}
              width={width}
              height={CHART_HEIGHT}
              viewBox={`0 0 ${width} ${CHART_HEIGHT}`}
              role="img"
              aria-label="網路下載與硬碟寫入速率趨勢曲線"
              className="block w-full touch-pan-y"
              onPointerMove={handlePointerMove}
              onPointerLeave={handlePointerLeave}
            >
              {/* Horizontal Gridlines & Y Labels */}
              {yTicks.map((tick, i) => (
                <g key={i}>
                  <line
                    x1={PAD.left}
                    y1={tick.y}
                    x2={PAD.left + innerW}
                    y2={tick.y}
                    stroke="var(--border-subtle)"
                    strokeWidth={1}
                    strokeDasharray={i === 0 ? undefined : '3 3'}
                  />
                  <text
                    x={PAD.left - 8}
                    y={tick.y + 4}
                    textAnchor="end"
                    fontSize={axisFontSize}
                    fill="var(--text-muted)"
                    className="font-mono-num"
                  >
                    {formatRate(tick.value)}
                  </text>
                </g>
              ))}

              {/* X Axis Labels */}
              {xTicks.map((tick, i) => {
                const anchor =
                  i === 0 ? 'start' : i === xTicks.length - 1 ? 'end' : 'middle';
                return (
                  <g key={i}>
                    <line
                      x1={tick.x}
                      y1={PAD.top + innerH}
                      x2={tick.x}
                      y2={PAD.top + innerH + 4}
                      stroke="var(--border-strong)"
                      strokeWidth={1}
                    />
                    <text
                      x={tick.x}
                      y={CHART_HEIGHT - 10}
                      textAnchor={anchor}
                      fontSize={axisFontSize}
                      fill="var(--text-muted)"
                      className="font-mono-num"
                    >
                      {tick.label}
                    </text>
                  </g>
                );
              })}

              {/* Area Fills */}
              {dlArea && (
                <path d={dlArea} fill="var(--accent-strong)" fillOpacity={0.08} />
              )}
              {recArea && (
                <path d={recArea} fill="var(--ok)" fillOpacity={0.08} />
              )}

              {/* Rate Curves */}
              {sorted.length >= 2 ? (
                <>
                  <path
                    d={dlLine}
                    fill="none"
                    stroke="var(--accent-strong)"
                    strokeWidth={2}
                    strokeLinejoin="round"
                    strokeLinecap="round"
                  />
                  <path
                    d={recLine}
                    fill="none"
                    stroke="var(--ok)"
                    strokeWidth={2}
                    strokeLinejoin="round"
                    strokeLinecap="round"
                  />
                </>
              ) : (
                <>
                  <circle
                    cx={toX(sorted[0].ts)}
                    cy={toY(sorted[0].dl_rate)}
                    r={4}
                    fill="var(--accent-strong)"
                  />
                  <circle
                    cx={toX(sorted[0].ts)}
                    cy={toY(sorted[0].rec_rate)}
                    r={4}
                    fill="var(--ok)"
                  />
                </>
              )}

              {/* Interrupted Heartbeat Marker */}
              {hasInterruptedMarker && (
                <g>
                  <line
                    x1={interruptedX}
                    y1={PAD.top}
                    x2={interruptedX}
                    y2={PAD.top + innerH}
                    stroke="var(--danger)"
                    strokeWidth={1.5}
                    strokeDasharray="4 4"
                  />
                  <text
                    x={interruptedX}
                    y={PAD.top - 7}
                    textAnchor={interruptedAnchor}
                    fontSize={axisFontSize}
                    fontWeight={600}
                    fill="var(--danger)"
                  >
                    最後存活
                  </text>
                </g>
              )}

              {/* Hover Crosshair & Highlight Dots */}
              {hoverPoint && (
                <g>
                  <line
                    x1={hoverX}
                    y1={PAD.top}
                    x2={hoverX}
                    y2={PAD.top + innerH}
                    stroke="var(--border-strong)"
                    strokeWidth={1}
                    strokeDasharray="3 3"
                  />
                  <circle
                    cx={hoverX}
                    cy={hoverDlY}
                    r={4}
                    fill="var(--accent-strong)"
                    stroke="var(--bg-surface)"
                    strokeWidth={1.5}
                  />
                  <circle
                    cx={hoverX}
                    cy={hoverRecY}
                    r={4}
                    fill="var(--ok)"
                    stroke="var(--bg-surface)"
                    strokeWidth={1.5}
                  />
                </g>
              )}
            </svg>

            {hoverPoint && width < 480 && (
              <div
                className="w-full rounded-b-md border-t p-2.5 text-xs"
                style={{
                  background: 'var(--bg-elevated)',
                  borderColor: 'var(--border-subtle)',
                }}
              >
                <div
                  className="mb-1.5 flex items-center justify-between gap-2 border-b pb-1"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <span
                    className="font-mono-num font-semibold"
                    style={{ color: 'var(--text-primary)' }}
                  >
                    {formatTimestamp(hoverPoint.ts)}
                  </span>
                  <span
                    className="shrink-0 rounded px-1.5 py-0.5 text-xs"
                    style={{
                      background: 'var(--bg-subtle)',
                      color: 'var(--text-secondary)',
                    }}
                  >
                    {formatResolutionLabel(hoverPoint.resolution)}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <div className="inline-flex items-center gap-1.5" style={{ color: 'var(--text-secondary)' }}>
                      <span
                        className="inline-block h-2 w-2 rounded-sm"
                        style={{ background: 'var(--accent-strong)' }}
                      />
                      網路下載
                    </div>
                    <div className="font-mono-num mt-0.5 font-semibold" style={{ color: 'var(--text-primary)' }}>
                      {formatRate(hoverPoint.dl_rate)}
                    </div>
                    {showDlPeak && (
                      <div className="font-mono-num text-xs" style={{ color: 'var(--text-muted)' }}>
                        峰值 {formatRate(hoverPoint.max_dl_rate)}
                      </div>
                    )}
                  </div>
                  <div>
                    <div className="inline-flex items-center gap-1.5" style={{ color: 'var(--text-secondary)' }}>
                      <span
                        className="inline-block h-2 w-2 rounded-sm"
                        style={{ background: 'var(--ok)' }}
                      />
                      硬碟寫入
                    </div>
                    <div className="font-mono-num mt-0.5 font-semibold" style={{ color: 'var(--text-primary)' }}>
                      {formatRate(hoverPoint.rec_rate)}
                    </div>
                    {showRecPeak && (
                      <div className="font-mono-num text-xs" style={{ color: 'var(--text-muted)' }}>
                        峰值 {formatRate(hoverPoint.max_rec_rate)}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* Floating Hover Tooltip */}
            {hoverPoint && (
              <div
                className={`pointer-events-none absolute top-3 z-10 w-64 rounded-md border p-2.5 text-xs ${width < 480 ? 'hidden' : ''}`}
                style={{
                  background: 'var(--bg-elevated)',
                  borderColor: 'var(--border-strong)',
                  boxShadow: 'var(--shadow-modal)',
                  left: tooltipOnLeft
                    ? Math.max(8, hoverX - 268)
                    : Math.min(width - 264, hoverX + 12),
                }}
              >
                <div
                  className="mb-1.5 flex items-center justify-between gap-2 border-b pb-1"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <span
                    className="font-mono-num font-semibold"
                    style={{ color: 'var(--text-primary)' }}
                  >
                    {formatTimestamp(hoverPoint.ts)}
                  </span>
                  <span
                    className="shrink-0 rounded px-1.5 py-0.5 text-xs"
                    style={{
                      background: 'var(--bg-subtle)',
                      color: 'var(--text-secondary)',
                    }}
                  >
                    {formatResolutionLabel(hoverPoint.resolution)}
                  </span>
                </div>

                <div className="space-y-1">
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5" style={{ color: 'var(--text-secondary)' }}>
                      <span
                        className="inline-block h-2 w-2 rounded-sm"
                        style={{ background: 'var(--accent-strong)' }}
                      />
                      網路下載
                    </span>
                    <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
                      {formatRate(hoverPoint.dl_rate)}
                    </span>
                  </div>
                  {showDlPeak && (
                    <div
                      className="font-mono-num text-right text-xs"
                      style={{ color: 'var(--text-muted)' }}
                    >
                      峰值 {formatRate(hoverPoint.max_dl_rate)}
                    </div>
                  )}

                  <div className="flex items-baseline justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5" style={{ color: 'var(--text-secondary)' }}>
                      <span
                        className="inline-block h-2 w-2 rounded-sm"
                        style={{ background: 'var(--ok)' }}
                      />
                      硬碟寫入
                    </span>
                    <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
                      {formatRate(hoverPoint.rec_rate)}
                    </span>
                  </div>
                  {showRecPeak && (
                    <div
                      className="font-mono-num text-right text-xs"
                      style={{ color: 'var(--text-muted)' }}
                    >
                      峰值 {formatRate(hoverPoint.max_rec_rate)}
                    </div>
                  )}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
