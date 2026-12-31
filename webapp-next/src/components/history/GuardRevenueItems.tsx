import {
  formatRmb,
  type ActiveGuardTier,
  type GuardMultiMonthBadge,
} from './historyHelpers';

interface GuardRevenueItemsProps {
  tiers: ActiveGuardTier[];
  multiMonth: GuardMultiMonthBadge | null;
  guardRevenue: number | null | undefined;
  boldAmount?: boolean;
}

export function GuardRevenueItems({
  tiers,
  multiMonth,
  guardRevenue,
  boldAmount = false,
}: GuardRevenueItemsProps) {
  const renderAmount = (amount: number) =>
    boldAmount ? (
      <strong style={{ color: 'var(--text-primary)' }}>{formatRmb(amount)}</strong>
    ) : (
      formatRmb(amount)
    );
  const fallbackHoverTitle = multiMonth ? `${multiMonth.label} · ${multiMonth.tooltip}` : undefined;

  if (tiers.length === 0) {
    return (
      <span title={fallbackHoverTitle}>
        上艦實付 {renderAmount(guardRevenue ?? 0)}
      </span>
    );
  }

  return (
    <>
      {tiers.map((t) => (
        <span key={t.key} title={t.tooltip}>
          {t.label} {renderAmount(t.revenue)}
        </span>
      ))}
    </>
  );
}
