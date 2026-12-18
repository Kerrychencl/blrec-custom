import { AlertTriangle, CheckCircle2, Play, Trash2 } from 'lucide-react';
import { basename, formatBytes, formatDuration } from '../../lib/format';
import type {
  InspectorAnomalyEvent,
  InspectorCompareResult,
  InspectorHealth,
  InspectorSideSummary,
} from '../../types/api';

function getHealthBadge(health: InspectorHealth) {
  if (health === 'clean') {
    return {
      label: '全程無缺損',
      bg: 'var(--success-soft)',
      color: 'var(--success)',
    };
  }
  if (health === 'minor') {
    return {
      label: '輕微異常',
      bg: 'var(--warn-soft)',
      color: 'var(--warn)',
    };
  }
  return {
    label: '有明顯缺損',
    bg: 'var(--danger-soft)',
    color: 'var(--danger)',
  };
}

function formatPreciseDuration(sec: number): string {
  const base = formatDuration(sec);
  const frac = (sec % 1).toFixed(2).slice(1);
  return `${base}${frac}`;
}

function formatBitrate(bps?: number): string {
  if (!bps || bps <= 0) return '-';
  if (bps >= 1_000_000) return `${(bps / 1_000_000).toFixed(2)} Mbps`;
  return `${Math.round(bps / 1_000)} kbps`;
}

function formatDurationDiff(diffSec: number): string {
  const abs = Math.abs(diffSec);
  if (abs < 0.01) return '0.00 秒';
  const sign = diffSec > 0 ? '+' : '-';
  if (abs >= 60) {
    return `${sign}${formatDuration(abs)} (${sign}${abs.toFixed(1)} 秒)`;
  }
  return `${sign}${abs.toFixed(2)} 秒`;
}

interface MpvPreviewPayload {
  path: string;
  anomalies: InspectorAnomalyEvent[];
  start_sec?: number;
  duration_sec?: number;
}

interface SideCardProps {
  side: InspectorSideSummary;
  isWinner: boolean;
  isLoser: boolean;
  recycled: boolean;
  recycling: boolean;
  onRecycle: (paths: string[], label: string) => void;
  onOpenMpv?: (payload: MpvPreviewPayload) => void;
}

function SideCard({
  side,
  isWinner,
  isLoser,
  recycled,
  recycling,
  onRecycle,
  onOpenMpv,
}: SideCardProps) {
  const badge = getHealthBadge(side.health);
  const inVideoAnomalies = side.anomalies.filter((a) => a.kind !== 'duration_shortfall');
  const primaryFile = side.files.length === 1 && side.files[0].readable ? side.files[0] : null;
  return (
    <div
      className="flex flex-col gap-3 rounded-lg border p-3.5"
      style={{
        background: 'var(--bg-canvas)',
        borderColor: isWinner ? 'var(--success)' : 'var(--border-subtle)',
      }}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
            {side.label}
          </span>
          {isWinner && (
            <span
              className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-semibold"
              style={{ background: 'var(--success-soft)', color: 'var(--success)' }}
            >
              <CheckCircle2 aria-hidden="true" className="h-3 w-3" />
              建議保留
            </span>
          )}
        </div>
        <span
          className="rounded px-2 py-0.5 text-xs font-semibold"
          style={{ background: badge.bg, color: badge.color }}
        >
          {badge.label}
        </span>
      </div>

      <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs">
        <div style={{ color: 'var(--text-muted)' }}>
          總時長：
          <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
            {formatPreciseDuration(side.total_duration_sec)}
          </span>
        </div>
        <div style={{ color: 'var(--text-muted)' }}>
          總大小：
          <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
            {formatBytes(side.total_size)}
          </span>
        </div>
        <div style={{ color: 'var(--text-muted)' }}>
          平均碼率：
          <span className="font-mono-num font-semibold" style={{ color: 'var(--text-primary)' }}>
            {formatBitrate(side.avg_bitrate_bps)}
          </span>
        </div>
        <div style={{ color: 'var(--text-muted)' }}>
          分段數：
          <span
            className="font-mono-num font-semibold"
            style={{ color: side.segment_count > 1 ? 'var(--warn)' : 'var(--text-primary)' }}
          >
            {side.segment_count} 支
          </span>
        </div>
        <div style={{ color: 'var(--text-muted)' }}>
          音畫長度差：
          <span
            className="font-mono-num font-semibold"
            style={{ color: side.max_av_diff_sec > 0.35 ? 'var(--danger)' : 'var(--text-primary)' }}
          >
            {side.max_av_diff_sec.toFixed(2)} 秒
          </span>
        </div>
        <div style={{ color: 'var(--text-muted)' }}>
          時間軸缺口：
          <span
            className="font-mono-num font-semibold"
            style={{ color: side.gap_count > 0 ? 'var(--danger)' : 'var(--success)' }}
          >
            {side.gap_count} 處（共 {side.total_gap_sec.toFixed(2)} 秒）
          </span>
        </div>
        <div style={{ color: 'var(--text-muted)' }}>
          倒退 / 解碼錯：
          <span
            className="font-mono-num font-semibold"
            style={{
              color:
                side.backward_jump_count > 0 || side.decode_error_count > 0
                  ? 'var(--danger)'
                  : 'var(--text-primary)',
            }}
          >
            {side.backward_jump_count} / {side.decode_error_count}
          </span>
        </div>
      </div>

      <div className="space-y-1 text-[11px]" style={{ color: 'var(--text-muted)' }}>
        {side.files.map((f) => {
          const fileAnoms = f.anomalies.filter((a) => a.kind !== 'duration_shortfall');
          return (
            <div key={f.path} className="flex items-center justify-between gap-2">
              <div className="min-w-0 flex-1 truncate font-mono-num" title={f.path}>
                {basename(f.path)}
                {f.width > 0
                  ? ` (${f.width}x${f.height}${f.fps ? ` ${f.fps.toFixed(0)}fps` : ''}${f.overall_bitrate_bps ? ` · ${formatBitrate(f.overall_bitrate_bps)}` : ''})`
                  : ''}
                {!f.readable && f.error ? ` — 錯誤：${f.error}` : ''}
              </div>
              {onOpenMpv && side.files.length > 1 && f.readable && fileAnoms.length > 0 && (
                <button
                  type="button"
                  onClick={() =>
                    onOpenMpv({
                      path: f.path,
                      anomalies: fileAnoms,
                      duration_sec: f.duration_sec,
                    })
                  }
                  className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium transition-colors hover:bg-[var(--bg-hover)]"
                  style={{
                    borderColor: 'var(--border-strong)',
                    color: 'var(--text-primary)',
                  }}
                  title="以 MPV 開啟此分段並在進度條顯示斷點刻度"
                >
                  <Play aria-hidden="true" className="h-2.5 w-2.5" />
                  MPV 帶斷點
                </button>
              )}
            </div>
          );
        })}
      </div>

      {side.anomalies.length > 0 && (
        <div
          className="max-h-40 space-y-1 overflow-y-auto rounded-md border p-2 text-xs"
          style={{
            background: 'var(--danger-soft)',
            borderColor: 'var(--danger)',
            color: 'var(--danger)',
          }}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 font-semibold">
            <div className="flex items-center gap-1">
              <AlertTriangle aria-hidden="true" className="h-3.5 w-3.5 shrink-0" />
              <span>異常時間點清單（共 {side.anomalies.length} 筆）</span>
            </div>
            {onOpenMpv && primaryFile && inVideoAnomalies.length > 0 && (
              <button
                type="button"
                onClick={() =>
                  onOpenMpv({
                    path: primaryFile.path,
                    anomalies: inVideoAnomalies,
                    duration_sec: primaryFile.duration_sec,
                  })
                }
                className="inline-flex h-6 cursor-pointer items-center gap-1 rounded border px-2 text-[11px] font-medium transition-colors hover:opacity-85"
                style={{
                  background: 'var(--bg-surface)',
                  borderColor: 'var(--danger)',
                  color: 'var(--text-primary)',
                }}
                title="不改動影片、不留雜檔，透過暫存章節開啟 MPV 顯示所有斷點刻度"
              >
                <Play aria-hidden="true" className="h-3 w-3" />
                用 MPV 帶斷點預覽
              </button>
            )}
          </div>
          {side.anomalies.map((a, idx) => {
            const canJump = Boolean(onOpenMpv && primaryFile && a.kind !== 'duration_shortfall');
            if (canJump && onOpenMpv && primaryFile) {
              return (
                <button
                  key={`${a.at_sec}-${idx}`}
                  type="button"
                  onClick={() =>
                    onOpenMpv({
                      path: primaryFile.path,
                      anomalies: inVideoAnomalies,
                      start_sec: a.at_sec,
                      duration_sec: primaryFile.duration_sec,
                    })
                  }
                  className="block w-full cursor-pointer rounded px-1 py-0.5 text-left font-mono-num text-[11px] transition-colors hover:bg-black/15 hover:underline"
                  title="點擊以 MPV 從此斷點前 5 秒開播（進度條含全部斷點刻度）"
                >
                  [{a.at_hms}] {a.detail}
                </button>
              );
            }
            return (
              <div key={`${a.at_sec}-${idx}`} className="font-mono-num text-[11px]">
                [{a.at_hms}] {a.detail}
              </div>
            );
          })}
        </div>
      )}

      {side.paths.length > 0 && (
        <div className="flex justify-end pt-1">
          {recycled ? (
            <span className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
              已移至資源回收桶
            </span>
          ) : (
            <button
              type="button"
              disabled={recycling}
              onClick={() => onRecycle(side.paths, side.label)}
              className="inline-flex h-7 cursor-pointer items-center gap-1 rounded border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
              style={{
                borderColor: isLoser ? 'var(--danger)' : 'var(--border-strong)',
                color: isLoser ? 'var(--danger)' : 'var(--text-secondary)',
              }}
            >
              <Trash2 aria-hidden="true" className="h-3.5 w-3.5" />
              {recycling ? '處理中...' : `將 ${side.label} 移至資源回收桶`}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

interface ComparisonResultCardProps {
  result: InspectorCompareResult;
  recycledSides: { left?: boolean; right?: boolean };
  recyclingSide: 'left' | 'right' | null;
  onRecycleSide: (side: 'left' | 'right', paths: string[], label: string) => void;
  onOpenMpv?: (payload: MpvPreviewPayload) => void;
}

export function ComparisonResultCard({
  result,
  recycledSides,
  recyclingSide,
  onRecycleSide,
  onOpenMpv,
}: ComparisonResultCardProps) {
  const diffAbs = Math.abs(result.duration_diff_sec);
  const bannerBg =
    result.winner === 'tie' ? 'var(--bg-subtle)' : 'var(--success-soft)';
  const bannerColor =
    result.winner === 'tie' ? 'var(--text-primary)' : 'var(--success)';

  return (
    <div
      className="space-y-3 rounded-lg border p-4"
      style={{
        background: 'var(--bg-surface)',
        borderColor: 'var(--border-subtle)',
      }}
    >
      <div
        className="flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2.5 text-xs"
        style={{
          background: bannerBg,
          borderColor: result.winner === 'tie' ? 'var(--border-strong)' : 'var(--success)',
          color: bannerColor,
        }}
      >
        <div className="min-w-0 flex-1 space-y-0.5">
          <div className="text-sm font-bold">裁決建議：{result.winner_label}</div>
          <div style={{ color: 'var(--text-primary)' }}>{result.reason}</div>
        </div>
        <div className="font-mono-num flex flex-wrap gap-x-3 text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
          {typeof result.bitrate_diff_bps === 'number' && (result.left.avg_bitrate_bps || result.right.avg_bitrate_bps) ? (
            <span>
              碼率：{formatBitrate(result.left.avg_bitrate_bps)} vs {formatBitrate(result.right.avg_bitrate_bps)}
            </span>
          ) : null}
          <span
            style={{
              color:
                diffAbs >= 300
                  ? 'var(--danger)'
                  : diffAbs > 20
                    ? 'var(--warn)'
                    : 'var(--text-secondary)',
            }}
          >
            時長差：{formatDurationDiff(result.duration_diff_sec)}
          </span>
        </div>
      </div>

      <div className="grid gap-3 md:grid-cols-2">
        <SideCard
          side={result.left}
          isWinner={result.winner === 'left'}
          isLoser={result.winner === 'right'}
          recycled={Boolean(recycledSides.left)}
          recycling={recyclingSide === 'left'}
          onRecycle={(paths, label) => onRecycleSide('left', paths, label)}
          onOpenMpv={onOpenMpv}
        />
        <SideCard
          side={result.right}
          isWinner={result.winner === 'right'}
          isLoser={result.winner === 'left'}
          recycled={Boolean(recycledSides.right)}
          recycling={recyclingSide === 'right'}
          onRecycle={(paths, label) => onRecycleSide('right', paths, label)}
          onOpenMpv={onOpenMpv}
        />
      </div>
    </div>
  );
}
