import type { QualityNumber, RunningStatus, StreamFormat } from '../types/api';
import { QUALITY_LABEL, STREAM_FORMAT_LABEL } from './constants.ts';

export function formatBytes(bytes: number | null | undefined, decimals?: number): string {
  if (bytes == null || !Number.isFinite(bytes) || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const exp = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  const val = bytes / 1024 ** exp;
  const resolvedDecimals = exp === 0 ? 0 : (decimals ?? (exp >= 4 ? 2 : 1));
  return `${val.toFixed(resolvedDecimals)} ${units[exp]}`;
}

export function formatRate(bytesPerSec: number | null | undefined): string {
  if (bytesPerSec == null || !Number.isFinite(bytesPerSec) || bytesPerSec <= 0) return '0 B/s';
  if (bytesPerSec >= 1024 ** 2) {
    return `${(bytesPerSec / 1024 ** 2).toFixed(2)} MB/s`;
  }
  if (bytesPerSec >= 1024) {
    return `${(bytesPerSec / 1024).toFixed(1)} KB/s`;
  }
  return `${Math.round(bytesPerSec)} B/s`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds <= 0) return '00:00:00';
  const total = Math.floor(seconds);
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  return [hrs, mins, secs].map((n) => String(n).padStart(2, '0')).join(':');
}

export function formatQuality(qn: QualityNumber | null | undefined): string {
  if (!qn) return '—';
  return QUALITY_LABEL[qn] ?? String(qn);
}

export function formatQualityLabel(
  qn: QualityNumber | null | undefined,
  isTranscoded?: boolean
): string {
  if (!qn) return '—';
  const base = formatQuality(qn);
  return isTranscoded ? `${base}（二壓）` : base;
}

export function formatStreamFormat(fmt: StreamFormat | string | null | undefined): string {
  if (!fmt) return '—';
  return STREAM_FORMAT_LABEL[fmt as StreamFormat] ?? fmt.toUpperCase();
}

export function formatRunningStatus(status: RunningStatus): string {
  switch (status) {
    case 'recording':
      return '錄製中';
    case 'remuxing':
      return '轉封裝中';
    case 'injecting':
      return '寫入中繼資料';
    case 'waiting':
      return '監控待機';
    case 'stopped':
      return '已停止';
    default:
      return status;
  }
}

export function formatLiveStatus(status: number): string {
  switch (status) {
    case 1:
      return '直播中';
    case 2:
      return '輪播中';
    default:
      return '未開播';
  }
}

export function formatFileStatus(status: string): string {
  switch (status) {
    case 'recording':
      return '錄製中';
    case 'remuxing':
      return '轉封裝中';
    case 'injecting':
      return '寫入中繼資料';
    case 'completed':
      return '已完成';
    case 'missing':
      return '檔案遺失';
    default:
      return '未知';
  }
}

export function basename(filePath: string | null | undefined): string {
  if (!filePath) return '';
  const parts = filePath.split(/[\\/]/);
  return parts[parts.length - 1] || filePath;
}

export function formatTimestamp(epochSeconds: number | null | undefined): string {
  if (!epochSeconds || epochSeconds <= 0) return '—';
  const d = new Date(epochSeconds * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function formatPercent(val: number | null | undefined, digits = 1): string {
  if (val == null || !Number.isFinite(val)) return '0.0%';
  return `${val.toFixed(digits)}%`;
}

export function calcProgressPercent(count: number, total: number): number {
  if (!total || total <= 0) return 0;
  return Math.max(0, Math.min(100, Math.round((count / total) * 100)));
}
