import { basename, calcProgressPercent, formatBytes } from '../lib/format';
import type { TaskStatus } from '../types/api';

interface PostprocessProgressProps {
  status: TaskStatus;
  compact?: boolean;
}

export function isTaskPostprocessing(st: TaskStatus): boolean {
  return (
    st.running_status === 'remuxing' ||
    st.running_status === 'injecting' ||
    st.postprocessor_status === 'remuxing' ||
    st.postprocessor_status === 'injecting'
  );
}

export function PostprocessProgress({ status, compact = false }: PostprocessProgressProps) {
  if (!isTaskPostprocessing(status)) return null;

  const isInjecting =
    status.postprocessor_status === 'injecting' || status.running_status === 'injecting';
  const stageLabel = isInjecting ? '寫入中繼資料' : '轉封裝中';
  const fileLabel = basename(status.postprocessing_path);
  const progress = status.postprocessing_progress;
  const hasDeterminate = Boolean(progress && progress.total > 0 && progress.count > 0);
  const pct =
    hasDeterminate && progress ? calcProgressPercent(progress.count, progress.total) : 0;

  return (
    <div className={compact ? 'min-w-[8rem] space-y-1' : 'space-y-1'}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5 text-xs">
        <span className="min-w-0 truncate font-medium" style={{ color: 'var(--warn)' }} title={fileLabel || stageLabel}>
          {stageLabel}
          {!compact && fileLabel ? `：${fileLabel}` : ''}
        </span>
        <span className="font-mono-num shrink-0 font-semibold" style={{ color: 'var(--warn)' }}>
          {hasDeterminate && progress
            ? compact
              ? `${pct}%`
              : `${formatBytes(progress.count)} / ${formatBytes(progress.total)} (${pct}%)`
            : '處理中...'}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={stageLabel}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={hasDeterminate ? pct : undefined}
        className="pp-track"
      >
        {hasDeterminate ? (
          <div className="pp-fill" style={{ width: `${pct}%` }} />
        ) : (
          <div className="pp-fill-indeterminate" />
        )}
      </div>
    </div>
  );
}
