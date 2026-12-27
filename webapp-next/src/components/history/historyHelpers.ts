import type {
  HistoryPostprocessStatus,
  HistorySession,
  HistorySessionStatus,
} from '../../types/api';

export const PAGE_SIZE = 10;

export const RANGE_OPTIONS: ReadonlyArray<{ label: string; hours: number }> = [
  { label: '1 小時', hours: 1 },
  { label: '6 小時', hours: 6 },
  { label: '24 小時', hours: 24 },
  { label: '7 天', hours: 168 },
  { label: '30 天', hours: 720 },
];

export const STATUS_OPTIONS: ReadonlyArray<{ label: string; value: '' | HistorySessionStatus }> = [
  { label: '全部', value: '' },
  { label: '異常中斷', value: 'interrupted' },
  { label: '正常結束', value: 'finished' },
  { label: '手動停止', value: 'cancelled' },
  { label: '本場未錄製', value: 'danmaku_only' },
  { label: '錄製中', value: 'recording' },
];

export const DAYS_OPTIONS: ReadonlyArray<{ label: string; value: number }> = [
  { label: '近 7 天', value: 7 },
  { label: '近 30 天', value: 30 },
  { label: '全部', value: 0 },
];

export function parseRoomParam(raw: string | null): number {
  if (!raw) return 0;
  const parsed = Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : 0;
}

export function normalizePathKey(path: string): string {
  return path.replace(/\\/g, '/').trim().toLowerCase();
}

export function stripPathQuotes(raw: string): string {
  const s = raw.trim();
  if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
    return s.slice(1, -1).trim();
  }
  return s;
}

export function isRemuxableVideoPath(path: string | null | undefined): boolean {
  if (!path) return false;
  const lower = path.trim().toLowerCase();
  return lower.endsWith('.m4s') || lower.endsWith('.flv');
}

export function formatRmb(yuan: number | null | undefined): string {
  if (yuan == null || !Number.isFinite(yuan)) return '—';
  const rounded = Math.round(yuan * 100) / 100;
  const normalized = Object.is(rounded, -0) ? 0 : rounded;
  return `¥${normalized.toLocaleString('en-US', {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  })}`;
}

export function getSessionStatusBadge(session: HistorySession): {
  label: string;
  bg: string;
  color: string;
  interrupted: boolean;
} {
  if (session.is_interrupted || session.status === 'interrupted') {
    return {
      label: '異常中斷',
      bg: 'var(--danger-soft)',
      color: 'var(--danger)',
      interrupted: true,
    };
  }
  switch (session.status) {
    case 'recording':
      return {
        label: '錄製中',
        bg: 'var(--live-soft)',
        color: 'var(--live)',
        interrupted: false,
      };
    case 'finished':
      return {
        label: '正常結束',
        bg: 'var(--ok-soft)',
        color: 'var(--ok)',
        interrupted: false,
      };
    case 'cancelled':
      return {
        label: '手動停止',
        bg: 'var(--bg-subtle)',
        color: 'var(--text-secondary)',
        interrupted: false,
      };
    case 'danmaku_only':
      return {
        label: '本場未錄製',
        bg: 'var(--warn-soft)',
        color: 'var(--warn)',
        interrupted: false,
      };
    default:
      return {
        label: session.status,
        bg: 'var(--bg-subtle)',
        color: 'var(--text-secondary)',
        interrupted: false,
      };
  }
}

export function getPostprocessBadge(status: HistoryPostprocessStatus): {
  label: string;
  bg: string;
  color: string;
  isError: boolean;
} {
  switch (status) {
    case 'completed':
      return { label: '已完成', bg: 'var(--ok-soft)', color: 'var(--ok)', isError: false };
    case 'processing':
      return { label: '轉檔中', bg: 'var(--warn-soft)', color: 'var(--warn)', isError: false };
    case 'pending':
      return { label: '等待中', bg: 'var(--warn-soft)', color: 'var(--warn)', isError: false };
    case 'partial_failed':
      return { label: '部分失敗', bg: 'var(--danger-soft)', color: 'var(--danger)', isError: true };
    case 'failed':
      return { label: '轉檔失敗', bg: 'var(--danger-soft)', color: 'var(--danger)', isError: true };
    case 'skipped':
      return {
        label: '已略過',
        bg: 'var(--bg-subtle)',
        color: 'var(--text-secondary)',
        isError: false,
      };
    default:
      return {
        label: '無',
        bg: 'var(--bg-subtle)',
        color: 'var(--text-muted)',
        isError: false,
      };
  }
}
