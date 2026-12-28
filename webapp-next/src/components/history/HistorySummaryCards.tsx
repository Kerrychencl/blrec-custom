import { formatBytes, formatRate } from '../../lib/format';
import type { HistorySessionSummary } from '../../types/api';

interface HistorySummaryCardsProps {
  summary: HistorySessionSummary;
  currentRoomLabel: string;
  isSingleSessionMode: boolean;
  activeStats: {
    avgDl: number;
    peakDl: number;
    avgRec: number;
    peakRec: number;
  };
}

export function HistorySummaryCards({
  summary,
  currentRoomLabel,
  isSingleSessionMode,
  activeStats,
}: HistorySummaryCardsProps) {
  return (
    <section
      aria-label="錄製歷史摘要"
      className="grid grid-cols-2 gap-3 lg:grid-cols-4"
    >
      <div
        className="min-w-0 rounded-lg border p-3.5"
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
          className="font-mono-num mt-1 text-lg font-bold sm:text-xl"
          style={{ color: 'var(--text-primary)' }}
        >
          {summary.total_sessions}
        </div>
        <div className="font-mono-num mt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
          正常結束 {summary.finished_count} · 手動停止 {summary.cancelled_count}
          {(summary.danmaku_only_count ?? 0) > 0 ? ` · 跳過錄製 ${summary.danmaku_only_count}` : ''}
        </div>
      </div>

      <div
        className="min-w-0 rounded-lg border p-3.5"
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
          className="font-mono-num mt-1 text-lg font-bold sm:text-xl"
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
        className="min-w-0 rounded-lg border p-3.5"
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
          className="font-mono-num mt-1 text-lg font-bold sm:text-xl"
          style={{ color: 'var(--text-primary)' }}
        >
          {formatBytes(summary.total_bytes)}
        </div>
        <div className="mt-1 truncate text-xs" style={{ color: 'var(--text-secondary)' }}>
          範圍：{currentRoomLabel}
        </div>
      </div>

      <div
        className="min-w-0 rounded-lg border p-3.5"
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
          <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5">
            <span className="shrink-0" style={{ color: 'var(--text-secondary)' }}>網路下載</span>
            <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
              {formatRate(activeStats.avgDl)} / {formatRate(activeStats.peakDl)}
            </span>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5">
            <span className="shrink-0" style={{ color: 'var(--text-secondary)' }}>硬碟寫入</span>
            <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
              {formatRate(activeStats.avgRec)} / {formatRate(activeStats.peakRec)}
            </span>
          </div>
        </div>
      </div>
    </section>
  );
}
