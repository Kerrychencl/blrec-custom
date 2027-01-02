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
  { label: '錄製中', value: 'recording' },
  { label: '正常結束', value: 'finished' },
  { label: '異常中斷', value: 'interrupted' },
  { label: '跳過錄製', value: 'danmaku_only' },
  { label: '手動停止', value: 'cancelled' },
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
  if (Math.abs(normalized) >= 100) {
    return `¥${Math.round(normalized).toLocaleString('en-US', {
      maximumFractionDigits: 0,
    })}`;
  }
  return `¥${normalized.toLocaleString('en-US', {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  })}`;
}

export function formatCompactAmount(yuan: number): string {
  if (!Number.isFinite(yuan) || yuan <= 0) return '0';
  const rounded = Math.round(yuan * 100) / 100;
  if (rounded >= 100) {
    return Math.round(rounded).toLocaleString('en-US', { maximumFractionDigits: 0 });
  }
  return rounded.toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 2 });
}

export interface GuardTierFields {
  guard_count?: number | null;
  guard_revenue_yuan?: number | null;
  guard_governor_count?: number | null;
  guard_admiral_count?: number | null;
  guard_captain_count?: number | null;
  guard_governor_revenue_yuan?: number | null;
  guard_admiral_revenue_yuan?: number | null;
  guard_captain_revenue_yuan?: number | null;
  guard_months?: number | null;
  guard_has_annual?: boolean | null;
  guard_governor_months?: number | null;
  guard_admiral_months?: number | null;
  guard_captain_months?: number | null;
  guard_governor_has_annual?: boolean | null;
  guard_admiral_has_annual?: boolean | null;
  guard_captain_has_annual?: boolean | null;
  guard_governor_annual_count?: number | null;
  guard_admiral_annual_count?: number | null;
  guard_captain_annual_count?: number | null;
}

export interface GuardMultiMonthBadge {
  label: string;
  detail: string;
  tooltip: string;
  isAnnual: boolean;
  months: number;
  totalCount: number;
}

export function getGuardMultiMonthBadge(
  data: GuardTierFields | null | undefined
): GuardMultiMonthBadge | null {
  if (!data) return null;
  const rawCount = Number(data.guard_count ?? 0);
  const tierSum =
    Number(data.guard_governor_count ?? 0) +
    Number(data.guard_admiral_count ?? 0) +
    Number(data.guard_captain_count ?? 0);
  const totalCount = Number.isFinite(tierSum) && tierSum > 0 ? tierSum : rawCount;
  const months = Number(data.guard_months ?? 0);
  if (
    !Number.isFinite(months) ||
    months <= 0 ||
    !Number.isFinite(totalCount) ||
    totalCount <= 0 ||
    months <= totalCount
  ) {
    return null;
  }
  const isAnnual = Boolean(data.guard_has_annual);
  const monthsText = months.toLocaleString();
  const countText = totalCount.toLocaleString();
  return {
    label: isAnnual ? `年艦·${monthsText}月` : `${monthsText}月`,
    detail: isAnnual ? `共 ${monthsText} 月，含年艦` : `共 ${monthsText} 月`,
    tooltip: isAnnual
      ? `${countText} 筆共 ${monthsText} 個月（含 12 個月以上年艦）`
      : `${countText} 筆共 ${monthsText} 個月`,
    isAnnual,
    months,
    totalCount,
  };
}

export interface ActiveGuardTier {
  key: 'governor' | 'admiral' | 'captain';
  label: '總督' | '提督' | '艦長';
  count: number;
  revenue: number;
  months: number;
  hasAnnual: boolean;
  annualCount: number;
  regularCount: number;
  tooltip: string;
}

const GUARD_TIER_ANNUAL_LABELS: Record<'governor' | 'admiral' | 'captain', '年總督' | '年提' | '年艦'> = {
  governor: '年總督',
  admiral: '年提',
  captain: '年艦',
};

function buildTierTooltip(
  label: '總督' | '提督' | '艦長',
  annualLabel: '年總督' | '年提' | '年艦',
  count: number,
  annualCount: number,
  regularCount: number,
  months: number
): string {
  const hasExtraMultiMonth =
    annualCount > 0 ? months > regularCount + annualCount * 12 : months > count;
  let base: string;
  if (annualCount > 0) {
    const parts: string[] = [];
    if (regularCount > 0) {
      parts.push(`${label} ${regularCount.toLocaleString()} 筆`);
    }
    parts.push(`${annualLabel} ${annualCount.toLocaleString()} 筆`);
    base = parts.join('、');
  } else {
    base = `${label} ${count.toLocaleString()} 筆`;
  }
  return hasExtraMultiMonth ? `${base}（共 ${months.toLocaleString()} 個月）` : base;
}

export function getActiveGuardTiers(data: GuardTierFields | null | undefined): ActiveGuardTier[] {
  if (!data) return [];
  const govMonths = Number(data.guard_governor_months ?? 0);
  const admMonths = Number(data.guard_admiral_months ?? 0);
  const capMonths = Number(data.guard_captain_months ?? 0);
  const hasPerTierMonths =
    (Number.isFinite(govMonths) && govMonths > 0) ||
    (Number.isFinite(admMonths) && admMonths > 0) ||
    (Number.isFinite(capMonths) && capMonths > 0);

  const rawTiers: Array<{
    key: 'governor' | 'admiral' | 'captain';
    label: '總督' | '提督' | '艦長';
    count: number;
    revenue: number;
    months: number;
    hasAnnual: boolean;
    rawAnnualCount: number;
  }> = [
    {
      key: 'governor',
      label: '總督',
      count: Number(data.guard_governor_count ?? 0),
      revenue: Number(data.guard_governor_revenue_yuan ?? 0),
      months: Number.isFinite(govMonths) && govMonths > 0 ? govMonths : 0,
      hasAnnual: Boolean(data.guard_governor_has_annual),
      rawAnnualCount: Number(data.guard_governor_annual_count ?? 0),
    },
    {
      key: 'admiral',
      label: '提督',
      count: Number(data.guard_admiral_count ?? 0),
      revenue: Number(data.guard_admiral_revenue_yuan ?? 0),
      months: Number.isFinite(admMonths) && admMonths > 0 ? admMonths : 0,
      hasAnnual: Boolean(data.guard_admiral_has_annual),
      rawAnnualCount: Number(data.guard_admiral_annual_count ?? 0),
    },
    {
      key: 'captain',
      label: '艦長',
      count: Number(data.guard_captain_count ?? 0),
      revenue: Number(data.guard_captain_revenue_yuan ?? 0),
      months: Number.isFinite(capMonths) && capMonths > 0 ? capMonths : 0,
      hasAnnual: Boolean(data.guard_captain_has_annual),
      rawAnnualCount: Number(data.guard_captain_annual_count ?? 0),
    },
  ];

  const active = rawTiers
    .filter((t) => Number.isFinite(t.count) && t.count > 0)
    .map<ActiveGuardTier>((t) => {
      const annualCount =
        Number.isFinite(t.rawAnnualCount) && t.rawAnnualCount > 0
          ? Math.min(t.count, Math.floor(t.rawAnnualCount))
          : t.hasAnnual
            ? 1
            : 0;
      const regularCount = Math.max(0, t.count - annualCount);
      const hasAnnual = t.hasAnnual || annualCount > 0;
      const annualLabel = GUARD_TIER_ANNUAL_LABELS[t.key];
      return {
        key: t.key,
        label: t.label,
        count: t.count,
        revenue: t.revenue,
        months: t.months,
        hasAnnual,
        annualCount,
        regularCount,
        tooltip: buildTierTooltip(t.label, annualLabel, t.count, annualCount, regularCount, t.months),
      };
    });

  // Backward-compatible fallback: if per-tier months are absent/0 and there is exactly 1 active tier
  if (!hasPerTierMonths && active.length === 1) {
    const totalMonths = Number(data.guard_months ?? 0);
    const totalAnnual = Boolean(data.guard_has_annual);
    const only = active[0];
    if (Number.isFinite(totalMonths) && totalMonths > only.count) {
      only.months = totalMonths;
      only.hasAnnual = only.hasAnnual || totalAnnual;
      if (only.annualCount === 0 && only.hasAnnual) {
        only.annualCount = 1;
        only.regularCount = Math.max(0, only.count - 1);
      }
      const annualLabel = GUARD_TIER_ANNUAL_LABELS[only.key];
      only.tooltip = buildTierTooltip(
        only.label,
        annualLabel,
        only.count,
        only.annualCount,
        only.regularCount,
        only.months
      );
    }
  }

  return active;
}

export function formatGuardCountSummary(data: GuardTierFields | null | undefined): string {
  const active = getActiveGuardTiers(data);
  if (active.length > 0) {
    return active.map((t) => `${t.label} ${t.count.toLocaleString()}`).join(' · ');
  }
  const total = Number(data?.guard_count ?? 0);
  if (Number.isFinite(total) && total > 0) {
    return `上艦 ${total.toLocaleString()}`;
  }
  return '艦長 0';
}

export function formatGuardCountDetail(data: GuardTierFields | null | undefined): string {
  const active = getActiveGuardTiers(data);
  if (active.length > 0) {
    return active
      .map((t) => {
        const annualLabel = GUARD_TIER_ANNUAL_LABELS[t.key];
        const hasExtraMultiMonth =
          t.annualCount > 0
            ? t.months > t.regularCount + t.annualCount * 12
            : t.months > t.count;
        let base: string;
        if (t.annualCount > 0) {
          const parts: string[] = [];
          if (t.regularCount > 0) {
            parts.push(`${t.label} ${t.regularCount.toLocaleString()}`);
          }
          parts.push(`${annualLabel} ${t.annualCount.toLocaleString()}`);
          base = parts.join('、');
        } else {
          base = `${t.label} ${t.count.toLocaleString()}`;
        }
        return hasExtraMultiMonth ? `${base}（共 ${t.months.toLocaleString()} 月）` : base;
      })
      .join(' · ');
  }
  const total = Number(data?.guard_count ?? 0);
  if (Number.isFinite(total) && total > 0) {
    const badge = getGuardMultiMonthBadge(data);
    return badge
      ? `上艦 ${total.toLocaleString()}（${badge.detail}）`
      : `上艦 ${total.toLocaleString()}`;
  }
  return '艦長 0';
}

export interface RevenueSegment {
  key: 'sc' | 'guard' | 'gift';
  label: string;
  amount: number;
  color: string;
}

export function getSortedRevenueSegments(
  guard: number | null | undefined,
  sc: number | null | undefined,
  gift: number | null | undefined,
  guardLabel = '艦'
): RevenueSegment[] {
  const raw: RevenueSegment[] = [
    { key: 'guard', label: guardLabel, amount: Number(guard ?? 0), color: 'var(--live)' },
    { key: 'sc', label: 'SC', amount: Number(sc ?? 0), color: 'var(--accent)' },
    { key: 'gift', label: '禮', amount: Number(gift ?? 0), color: 'var(--ok)' },
  ];
  return raw.filter((item) => Number.isFinite(item.amount) && item.amount > 0);
}

export function formatRevenueBreakdown(
  data: GuardTierFields,
  guard: number | null | undefined,
  sc: number | null | undefined,
  gift: number | null | undefined
): string {
  const active = getActiveGuardTiers(data);
  let guardWithMonths: string;
  if (active.length > 0) {
    guardWithMonths = active.map((t) => `${t.tooltip} ${formatRmb(t.revenue)}`).join(' · ');
  } else {
    const guardPart = `艦 ${formatRmb(guard ?? 0)}`;
    const guardMultiMonth = getGuardMultiMonthBadge(data);
    guardWithMonths = guardMultiMonth ? `${guardPart}（${guardMultiMonth.detail}）` : guardPart;
  }
  return `${guardWithMonths} · SC ${formatRmb(sc ?? 0)} · 禮 ${formatRmb(gift ?? 0)}`;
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
        label: '跳過錄製',
        bg: 'var(--info-soft)',
        color: 'var(--info)',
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
