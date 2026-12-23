import { useEffect, useState, type FormEvent } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';

interface HistoryPaginationProps {
  page: number;
  totalPages: number;
  total: number;
  rangeStart: number;
  rangeEnd: number;
  unitLabel: string;
  loading: boolean;
  onPageChange: (nextPage: number) => void;
  className?: string;
}

export function HistoryPagination({
  page,
  totalPages,
  total,
  rangeStart,
  rangeEnd,
  unitLabel,
  loading,
  onPageChange,
  className = '',
}: HistoryPaginationProps) {
  const [jumpInput, setJumpInput] = useState(String(page + 1));

  useEffect(() => {
    setJumpInput(String(page + 1));
  }, [page]);

  const handleJump = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (loading || totalPages <= 1) return;
    const parsed = Number.parseInt(jumpInput.trim(), 10);
    if (Number.isNaN(parsed)) {
      setJumpInput(String(page + 1));
      return;
    }
    const clamped = Math.min(totalPages, Math.max(1, parsed));
    setJumpInput(String(clamped));
    if (clamped - 1 !== page) {
      onPageChange(clamped - 1);
    }
  };

  return (
    <div className={`flex flex-col items-stretch gap-2 text-xs sm:flex-row sm:flex-wrap sm:items-center sm:justify-between ${className}`}>
      <span className="font-mono-num text-center sm:text-left" style={{ color: 'var(--text-muted)' }}>
        顯示第 {rangeStart}–{rangeEnd} 筆，共 {total} {unitLabel}
      </span>

      <div className="flex flex-wrap items-center justify-between gap-2 sm:justify-end">
        <button
          type="button"
          disabled={page === 0 || loading}
          onClick={() => onPageChange(Math.max(0, page - 1))}
          className="flex h-8 min-h-[36px] cursor-pointer items-center gap-1 rounded-md border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-40 sm:min-h-0"
          style={{
            borderColor: 'var(--border-strong)',
            color: 'var(--text-primary)',
          }}
        >
          <ChevronLeft aria-hidden="true" className="h-3.5 w-3.5" />
          上一頁
        </button>

        <form onSubmit={handleJump} className="inline-flex items-center gap-1.5">
          <input
            type="text"
            inputMode="numeric"
            pattern="[0-9]*"
            aria-label="輸入頁碼"
            disabled={loading || totalPages <= 1}
            value={jumpInput}
            onChange={(e) => setJumpInput(e.target.value.replace(/[^\d]/g, ''))}
            onBlur={() => {
              if (!jumpInput.trim()) setJumpInput(String(page + 1));
            }}
            className="font-mono-num h-8 w-11 rounded-md border px-1.5 text-center text-xs disabled:opacity-50 sm:w-12"
            style={{
              background: 'var(--bg-elevated)',
              borderColor: 'var(--border-strong)',
              color: 'var(--text-primary)',
            }}
          />
          <span className="font-mono-num" style={{ color: 'var(--text-secondary)' }}>
            / {totalPages}
          </span>
          {totalPages > 1 && (
            <button
              type="submit"
              disabled={loading}
              className="h-8 min-h-[36px] cursor-pointer rounded-md border px-2 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-40 sm:min-h-0"
              style={{
                borderColor: 'var(--border-strong)',
                color: 'var(--text-primary)',
              }}
            >
              跳轉
            </button>
          )}
        </form>

        <button
          type="button"
          disabled={page + 1 >= totalPages || loading}
          onClick={() => onPageChange(Math.min(totalPages - 1, page + 1))}
          className="flex h-8 min-h-[36px] cursor-pointer items-center gap-1 rounded-md border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-40 sm:min-h-0"
          style={{
            borderColor: 'var(--border-strong)',
            color: 'var(--text-primary)',
          }}
        >
          下一頁
          <ChevronRight aria-hidden="true" className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
}
