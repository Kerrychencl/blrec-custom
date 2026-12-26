import { FileVideo, Loader2 } from 'lucide-react';
import type {
  HistoryPostprocessStatus,
  HistorySessionStatus,
  ManualRemuxJob,
} from '../../types/api';
import { isRemuxableVideoPath, normalizePathKey } from './historyHelpers';

export interface RemuxFileButtonProps {
  displayPath: string;
  postprocessStatus: HistoryPostprocessStatus;
  sessionStatus?: HistorySessionStatus;
  hasFailedRetry: boolean;
  activeJobsByPath?: Map<string, ManualRemuxJob>;
  submittingPaths?: Set<string>;
  onRemux?: (sourcePath: string) => void;
}

export function RemuxFileButton({
  displayPath,
  postprocessStatus,
  sessionStatus,
  hasFailedRetry,
  activeJobsByPath,
  submittingPaths,
  onRemux,
}: RemuxFileButtonProps) {
  if (
    !onRemux ||
    sessionStatus === 'recording' ||
    hasFailedRetry ||
    postprocessStatus === 'processing' ||
    !isRemuxableVideoPath(displayPath)
  ) {
    return null;
  }

  const remuxKey = normalizePathKey(displayPath);
  const activeRemuxJob = activeJobsByPath?.get(remuxKey);
  const isSubmitting = Boolean(submittingPaths?.has(remuxKey));
  const isBusy = isSubmitting || activeRemuxJob != null;
  const remuxPct = activeRemuxJob
    ? Math.max(0, Math.min(100, Math.round((activeRemuxJob.progress || 0) * 100)))
    : 0;

  return (
    <button
      type="button"
      disabled={isBusy}
      onClick={() => onRemux(displayPath)}
      title="將此檔案無損補轉封裝為 MP4"
      className="inline-flex h-6 min-h-[36px] cursor-pointer items-center gap-1 rounded border px-2 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-60 sm:min-h-0"
      style={{
        borderColor: isBusy ? 'var(--warn)' : 'var(--border-strong)',
        color: isBusy ? 'var(--warn)' : 'var(--text-primary)',
      }}
    >
      {isBusy ? (
        <Loader2 aria-hidden="true" className="h-3 w-3 animate-spin" />
      ) : (
        <FileVideo aria-hidden="true" className="h-3 w-3" />
      )}
      {isSubmitting
        ? '啟動中...'
        : activeRemuxJob
          ? activeRemuxJob.status === 'running' && remuxPct > 0
            ? `轉檔中 ${remuxPct}%`
            : '轉檔中...'
          : '補轉 MP4'}
    </button>
  );
}
