import { Ban, RotateCcw } from 'lucide-react';

export type SkipLivePillVariant = 'compact' | 'standard' | 'table-mobile' | 'table-desktop';

interface SkipLiveStatusPillProps {
  isSkipping: boolean;
  isTitleFiltered: boolean;
  canSkipLive: boolean;
  busy: boolean;
  autoResumeOnTitleChange: boolean;
  matchedTitleFilter?: string | null;
  variant: SkipLivePillVariant;
  onResume: () => void;
  onSkip: () => void;
}

const PILL_STYLE = {
  background: 'var(--warn-soft)',
  borderColor: 'rgba(245, 158, 11, 0.34)',
  color: 'var(--warn)',
};

const RESUME_BTN_STYLE = {
  background: 'rgba(245, 158, 11, 0.2)',
  borderColor: 'rgba(245, 158, 11, 0.3)',
  color: 'var(--warn)',
};

const SKIP_BTN_STYLE = {
  background: 'rgba(239, 68, 68, 0.14)',
  borderColor: 'rgba(245, 158, 11, 0.3)',
  color: 'var(--danger)',
};

export function SkipLiveStatusPill({
  isSkipping,
  isTitleFiltered,
  canSkipLive,
  busy,
  autoResumeOnTitleChange,
  matchedTitleFilter,
  variant,
  onResume,
  onSkip,
}: SkipLiveStatusPillProps) {
  if (!isSkipping && !isTitleFiltered) return null;

  const isCompact = variant === 'compact';
  const isTableDesktop = variant === 'table-desktop';
  const isSmallIcon = isCompact || isTableDesktop;

  const containerClass = isCompact
    ? 'inline-flex h-7 min-w-0 flex-1 max-w-[260px] items-stretch overflow-hidden rounded-md border sm:h-6'
    : isTableDesktop
      ? 'inline-flex h-7 items-stretch overflow-hidden rounded-md border'
      : variant === 'standard'
        ? 'inline-flex min-h-[34px] max-w-full items-stretch overflow-hidden rounded-md border sm:h-7 sm:min-h-0'
        : 'inline-flex min-h-[34px] max-w-full items-stretch overflow-hidden rounded-md border';

  const btnClass = isCompact
    ? 'inline-flex shrink-0 items-center gap-1 whitespace-nowrap border-r px-2 text-[11px] font-semibold leading-none transition-colors hover:brightness-110 disabled:opacity-50'
    : isTableDesktop
      ? 'inline-flex shrink-0 items-center gap-1 whitespace-nowrap border-r px-2.5 text-[11px] font-semibold leading-none transition-colors hover:brightness-110 disabled:opacity-50'
      : variant === 'table-mobile'
        ? 'inline-flex shrink-0 items-center gap-1 whitespace-nowrap border-r px-3 text-xs font-semibold leading-none transition-colors hover:brightness-110 disabled:opacity-50'
        : 'inline-flex shrink-0 items-center gap-1 whitespace-nowrap border-r px-2.5 text-xs font-semibold leading-none transition-colors hover:brightness-110 disabled:opacity-50';

  const iconClass = isSmallIcon ? 'h-3 w-3' : 'h-3.5 w-3.5';

  if (isSkipping) {
    const label = isCompact
      ? autoResumeOnTitleChange
        ? '改題／下次開播恢復'
        : '下次開播自動恢復'
      : isTableDesktop
        ? autoResumeOnTitleChange
          ? '改標題／下次開播恢復'
          : '下次開播自動恢復'
        : variant === 'table-mobile'
          ? autoResumeOnTitleChange
            ? '改標題或下次開播／重推流自動恢復'
            : '下次開播／重推流自動恢復'
          : autoResumeOnTitleChange
            ? '改標題或下次開播自動恢復'
            : '下次開播自動恢復';

    return (
      <div
        className={containerClass}
        style={PILL_STYLE}
        title={
          autoResumeOnTitleChange
            ? '本場已跳過，改標題或下次開播／重推流自動恢復（點擊「恢復錄製」立即恢復）'
            : '本場已跳過，下次開播／重推流自動恢復（點擊「恢復錄製」立即恢復）'
        }
      >
        <button
          type="button"
          disabled={busy}
          onClick={onResume}
          className={btnClass}
          style={RESUME_BTN_STYLE}
        >
          <RotateCcw aria-hidden="true" className={iconClass} />
          恢復錄製
        </button>
        {isCompact ? (
          <span className="flex min-w-0 flex-1 items-center justify-center px-2.5 text-[11px] font-medium leading-none">
            <span className="truncate">{label}</span>
          </span>
        ) : (
          <span
            className={
              isTableDesktop
                ? 'inline-flex items-center whitespace-nowrap px-2.5 text-[11px] font-medium leading-none'
                : 'inline-flex items-center px-3 text-[11px] font-medium leading-tight'
            }
          >
            {label}
          </span>
        )}
      </div>
    );
  }

  const filterLabel = isCompact
    ? canSkipLive
      ? '標題規則跳過'
      : '標題規則跳過・改題恢復'
    : isTableDesktop
      ? '改標題後自動開始'
      : '因標題規則跳過・改標題後自動開始';

  return (
    <div
      className={containerClass}
      style={PILL_STYLE}
      title={
        matchedTitleFilter
          ? `因標題規則跳過・改標題後自動開始（命中：${matchedTitleFilter}）`
          : '因標題規則跳過・改標題後自動開始'
      }
    >
      {canSkipLive && (
        <button
          type="button"
          disabled={busy}
          onClick={onSkip}
          title="停止本場錄製並刪除半成品，下次開播自動恢復"
          className={btnClass}
          style={SKIP_BTN_STYLE}
        >
          <Ban aria-hidden="true" className={iconClass} />
          本場不錄
        </button>
      )}
      {isCompact ? (
        <span className="flex min-w-0 flex-1 items-center justify-center px-2.5 text-[11px] font-medium leading-none">
          <span className="truncate">{filterLabel}</span>
        </span>
      ) : (
        <span
          className={
            isTableDesktop
              ? 'inline-flex items-center whitespace-nowrap px-2.5 text-[11px] font-medium leading-none'
              : 'inline-flex items-center px-3 text-[11px] font-medium leading-tight'
          }
        >
          {filterLabel}
        </span>
      )}
    </div>
  );
}
