import test from 'node:test';
import assert from 'node:assert/strict';
import {
  formatCompactAmount,
  formatRmb,
  getActiveGuardTiers,
  getGuardMultiMonthBadge,
  getSessionStatusBadge,
  stripPathQuotes,
} from './historyHelpers.ts';
import type { HistorySession } from '../../types/api';

test('stripPathQuotes strips matching outer single or double quotes and trims whitespace', () => {
  assert.equal(stripPathQuotes('  "C:\\Videos\\test.mp4"  '), 'C:\\Videos\\test.mp4');
  assert.equal(stripPathQuotes(" '/tmp/demo.flv' "), '/tmp/demo.flv');
  assert.equal(stripPathQuotes('  "nested space.mp4" '), 'nested space.mp4');
  assert.equal(stripPathQuotes('"mismatched.mp4\''), '"mismatched.mp4\'');
  assert.equal(stripPathQuotes('  plain/path.m4s  '), 'plain/path.m4s');
});

test('formatRmb formats nullish, negative zero, small decimals, and large values', () => {
  assert.equal(formatRmb(null), '—');
  assert.equal(formatRmb(undefined), '—');
  assert.equal(formatRmb(Number.NaN), '—');
  assert.equal(formatRmb(-0.001), '¥0');
  assert.equal(formatRmb(19.8), '¥19.8');
  assert.equal(formatRmb(99.99), '¥99.99');
  assert.equal(formatRmb(100), '¥100');
  assert.equal(formatRmb(1999.6), '¥2,000');
});

test('formatCompactAmount formats non-positive, small, and large amounts', () => {
  assert.equal(formatCompactAmount(0), '0');
  assert.equal(formatCompactAmount(-5), '0');
  assert.equal(formatCompactAmount(Number.NaN), '0');
  assert.equal(formatCompactAmount(19.8), '19.8');
  assert.equal(formatCompactAmount(138.4), '138');
  assert.equal(formatCompactAmount(12345.6), '12,346');
});

test('getGuardMultiMonthBadge returns null when not multi-month and formats annual/regular badges', () => {
  assert.equal(getGuardMultiMonthBadge(null), null);
  assert.equal(getGuardMultiMonthBadge({ guard_count: 2, guard_months: 2 }), null);
  assert.equal(getGuardMultiMonthBadge({ guard_count: 0, guard_months: 3 }), null);

  const regular = getGuardMultiMonthBadge({
    guard_captain_count: 2,
    guard_months: 5,
    guard_has_annual: false,
  });
  assert.deepEqual(regular, {
    label: '5月',
    detail: '共 5 月',
    tooltip: '2 筆共 5 個月',
    isAnnual: false,
    months: 5,
    totalCount: 2,
  });

  const annual = getGuardMultiMonthBadge({
    guard_count: 99,
    guard_admiral_count: 1,
    guard_captain_count: 1,
    guard_months: 13,
    guard_has_annual: true,
  });
  assert.deepEqual(annual, {
    label: '年艦·13月',
    detail: '共 13 月，含年艦',
    tooltip: '2 筆共 13 個月（含 12 個月以上年艦）',
    isAnnual: true,
    months: 13,
    totalCount: 2,
  });
});

test('getActiveGuardTiers computes per-tier annual splits and single-tier fallback', () => {
  assert.deepEqual(getActiveGuardTiers(null), []);

  const tiers = getActiveGuardTiers({
    guard_governor_count: 1,
    guard_governor_revenue_yuan: 19998,
    guard_governor_months: 1,
    guard_captain_count: 3,
    guard_captain_revenue_yuan: 2376,
    guard_captain_months: 16,
    guard_captain_has_annual: true,
    guard_captain_annual_count: 1,
  });
  assert.equal(tiers.length, 2);
  assert.equal(tiers[0].key, 'governor');
  assert.equal(tiers[0].tooltip, '總督 1 筆');
  assert.equal(tiers[1].key, 'captain');
  assert.equal(tiers[1].annualCount, 1);
  assert.equal(tiers[1].regularCount, 2);
  assert.equal(tiers[1].tooltip, '艦長 2 筆、年艦 1 筆（共 16 個月）');

  const fallback = getActiveGuardTiers({
    guard_captain_count: 2,
    guard_captain_revenue_yuan: 2138,
    guard_months: 13,
    guard_has_annual: true,
  });
  assert.equal(fallback.length, 1);
  assert.equal(fallback[0].months, 13);
  assert.equal(fallback[0].annualCount, 1);
  assert.equal(fallback[0].regularCount, 1);
  assert.equal(fallback[0].tooltip, '艦長 1 筆、年艦 1 筆');
});

test('getSessionStatusBadge maps interrupted override and all known session statuses', () => {
  const makeSession = (
    status: HistorySession['status'],
    isInterrupted = false
  ): HistorySession =>
    ({
      status,
      is_interrupted: isInterrupted,
    }) as HistorySession;

  assert.equal(getSessionStatusBadge(makeSession('finished', true)).label, '異常中斷');
  assert.equal(getSessionStatusBadge(makeSession('finished', true)).interrupted, true);
  assert.equal(getSessionStatusBadge(makeSession('interrupted')).label, '異常中斷');
  assert.equal(getSessionStatusBadge(makeSession('recording')).label, '錄製中');
  assert.equal(getSessionStatusBadge(makeSession('finished')).label, '正常結束');
  assert.equal(getSessionStatusBadge(makeSession('cancelled')).label, '手動停止');
  assert.equal(getSessionStatusBadge(makeSession('danmaku_only')).label, '跳過錄製');
});
