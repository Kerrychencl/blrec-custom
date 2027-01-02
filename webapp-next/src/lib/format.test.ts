import test from 'node:test';
import assert from 'node:assert/strict';
import { formatBytes } from './format.ts';

test('formatBytes handles nullish, non-positive, and non-finite inputs', () => {
  assert.equal(formatBytes(null), '0 B');
  assert.equal(formatBytes(undefined), '0 B');
  assert.equal(formatBytes(0), '0 B');
  assert.equal(formatBytes(-1024), '0 B');
  assert.equal(formatBytes(Number.NaN), '0 B');
  assert.equal(formatBytes(Number.POSITIVE_INFINITY), '0 B');
});

test('formatBytes formats bytes through terabytes with adaptive precision', () => {
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(1536), '1.5 KB');
  assert.equal(formatBytes(12.3 * 1024 ** 3), '12.3 GB');
  assert.equal(formatBytes(1024 ** 4), '1.00 TB');
  assert.equal(formatBytes(1.26 * 1024 ** 4), '1.26 TB');
  assert.equal(formatBytes(2.5 * 1024 ** 4), '2.50 TB');
});

test('formatBytes honors explicit decimals parameter while keeping bytes integer', () => {
  assert.equal(formatBytes(512, 2), '512 B');
  assert.equal(formatBytes(1536, 0), '2 KB');
  assert.equal(formatBytes(1536, 1), '1.5 KB');
  assert.equal(formatBytes(1536, 2), '1.50 KB');
  assert.equal(formatBytes(12.34 * 1024 ** 3, 2), '12.34 GB');
  assert.equal(formatBytes(1.26 * 1024 ** 4, 1), '1.3 TB');
});
