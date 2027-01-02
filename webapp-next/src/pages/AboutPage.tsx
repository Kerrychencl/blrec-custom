import { Fragment, useCallback, useEffect, useState, type ReactNode } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Download,
  ExternalLink,
  Info,
  RefreshCw,
  RotateCw,
  XCircle,
} from 'lucide-react';
import { api } from '../api/client';
import { Modal } from '../components/Modal';
import { useLiveMonitor } from '../context/LiveMonitorContext';
import { useToast } from '../context/ToastContext';
import { formatBytes, formatPercent, formatTimestamp } from '../lib/format';
import type { AppInfo, UpdateSettingsData, UpdateStatus } from '../types/api';

const PROJECT_LINKS: ReadonlyArray<{ label: string; text: string; href: string }> = [
  {
    label: '專案主頁',
    text: 'https://github.com/Kerrychencl/blrec-custom',
    href: 'https://github.com/Kerrychencl/blrec-custom',
  },
  {
    label: '授權條款',
    text: 'GNU GPLv3',
    href: 'https://choosealicense.com/licenses/gpl-3.0',
  },
];

const CHECK_INTERVAL_OPTIONS = [1, 6, 12, 24] as const;

function formatPublishedAt(iso: string | null | undefined): string {
  if (!iso) return '—';
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return iso;
  return formatTimestamp(ms / 1000);
}

function formatLastResultTime(ts: number | string | null | undefined): string {
  if (ts == null) return '';
  if (typeof ts === 'number') return formatTimestamp(ts);
  const ms = Date.parse(ts);
  if (Number.isFinite(ms)) return formatTimestamp(ms / 1000);
  return String(ts);
}

const INLINE_MD_RE =
  /`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|\*\*([^\n]+?)\*\*|(https?:\/\/[^\s<>()]+)|\*([^*\n]+)\*/g;
const TRAILING_URL_PUNCT_RE = /[.,;:!?)\]）】。，、；：]+$/;

function renderInlineMarkdown(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let lastIndex = 0;
  let tokenIdx = 0;
  const re = new RegExp(INLINE_MD_RE.source, 'g');
  let match: RegExpExecArray | null;

  while ((match = re.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }
    const key = `${keyPrefix}-${tokenIdx++}`;
    if (match[1] !== undefined) {
      nodes.push(
        <code
          key={key}
          className="rounded px-1 py-0.5 font-mono text-[11px]"
          style={{
            background: 'var(--bg-subtle)',
            color: 'var(--text-primary)',
          }}
        >
          {match[1]}
        </code>
      );
    } else if (match[2] !== undefined && match[3] !== undefined) {
      nodes.push(
        <a
          key={key}
          href={match[3]}
          target="_blank"
          rel="noopener noreferrer"
          className="underline underline-offset-2 hover:opacity-85"
          style={{ color: 'var(--accent-strong)' }}
        >
          {renderInlineMarkdown(match[2], `${key}-a`)}
        </a>
      );
    } else if (match[4] !== undefined) {
      nodes.push(
        <strong key={key} className="font-semibold" style={{ color: 'var(--text-primary)' }}>
          {renderInlineMarkdown(match[4], `${key}-b`)}
        </strong>
      );
    } else if (match[5] !== undefined) {
      const rawUrl = match[5];
      const punctMatch = rawUrl.match(TRAILING_URL_PUNCT_RE);
      const url = punctMatch ? rawUrl.slice(0, -punctMatch[0].length) : rawUrl;
      const trailing = punctMatch ? punctMatch[0] : '';
      nodes.push(
        <Fragment key={key}>
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className="break-all underline underline-offset-2 hover:opacity-85"
            style={{ color: 'var(--accent-strong)' }}
          >
            {url}
          </a>
          {trailing}
        </Fragment>
      );
    } else if (match[6] !== undefined) {
      nodes.push(
        <em key={key} className="italic">
          {renderInlineMarkdown(match[6], `${key}-i`)}
        </em>
      );
    }
    lastIndex = re.lastIndex;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }
  return nodes;
}

function ReleaseNotesMarkdown({ content }: { content: string }) {
  const lines = content.replace(/\r\n?/g, '\n').split('\n');
  const blocks: ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const rawLine = lines[i];
    const trimmed = rawLine.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Fenced code block
    if (trimmed.startsWith('```')) {
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      blocks.push(
        <pre
          key={`code-${i}`}
          className="scroller overflow-x-auto rounded-md border px-3 py-2 font-mono text-[11px] leading-relaxed"
          style={{
            background: 'var(--bg-subtle)',
            borderColor: 'var(--border-subtle)',
            color: 'var(--text-primary)',
          }}
        >
          <code>{codeLines.join('\n')}</code>
        </pre>
      );
      continue;
    }

    // Horizontal rule
    if (/^(?:-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push(
        <hr key={`hr-${i}`} className="my-2 border-t" style={{ borderColor: 'var(--border-subtle)' }} />
      );
      i += 1;
      continue;
    }

    // Heading (# .. ####)
    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      const level = headingMatch[1].length;
      const headingText = headingMatch[2].trim();
      const headingClass =
        level === 1
          ? 'text-sm font-bold pt-1'
          : level === 2
            ? 'text-[13px] font-semibold pt-1.5 border-b pb-1'
            : 'text-xs font-semibold pt-1';
      blocks.push(
        <div
          key={`h-${i}`}
          className={headingClass}
          style={{
            color: 'var(--text-primary)',
            borderColor: level === 2 ? 'var(--border-subtle)' : undefined,
          }}
        >
          {renderInlineMarkdown(headingText, `h-${i}`)}
        </div>
      );
      i += 1;
      continue;
    }

    // Blockquote
    if (trimmed.startsWith('>')) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''));
        i += 1;
      }
      blocks.push(
        <blockquote
          key={`q-${i}`}
          className="border-l-2 pl-3 text-xs leading-relaxed"
          style={{ borderColor: 'var(--border-strong)', color: 'var(--text-muted)' }}
        >
          {quoteLines.map((ql, qIdx) => (
            <div key={qIdx}>{renderInlineMarkdown(ql, `q-${i}-${qIdx}`)}</div>
          ))}
        </blockquote>
      );
      continue;
    }

    // Unordered list
    if (/^\s*[-*+]\s+/.test(rawLine)) {
      const items: Array<{ indent: number; text: string }> = [];
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        const m = lines[i].match(/^(\s*)[-*+]\s+(.*)$/);
        if (m) {
          items.push({ indent: m[1].length, text: m[2].trim() });
        }
        i += 1;
      }
      blocks.push(
        <ul key={`ul-${i}`} className="list-disc space-y-1.5 pl-4 text-xs leading-relaxed">
          {items.map((item, idx) => (
            <li
              key={idx}
              className={item.indent >= 2 ? 'ml-3 list-[circle]' : undefined}
            >
              {renderInlineMarkdown(item.text, `ul-${i}-${idx}`)}
            </li>
          ))}
        </ul>
      );
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(rawLine)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, '').trim());
        i += 1;
      }
      blocks.push(
        <ol key={`ol-${i}`} className="list-decimal space-y-1.5 pl-5 text-xs leading-relaxed">
          {items.map((itemText, idx) => (
            <li key={idx}>{renderInlineMarkdown(itemText, `ol-${i}-${idx}`)}</li>
          ))}
        </ol>
      );
      continue;
    }

    // Paragraph
    const paraLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== '' &&
      !lines[i].trim().startsWith('```') &&
      !/^(#{1,4})\s+/.test(lines[i].trim()) &&
      !/^(?:-{3,}|\*{3,}|_{3,})$/.test(lines[i].trim()) &&
      !lines[i].trim().startsWith('>') &&
      !/^\s*[-*+]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i])
    ) {
      paraLines.push(lines[i].trim());
      i += 1;
    }
    blocks.push(
      <p key={`p-${i}`} className="text-xs leading-relaxed">
        {paraLines.map((pl, pIdx) => (
          <Fragment key={pIdx}>
            {pIdx > 0 && <br />}
            {renderInlineMarkdown(pl, `p-${i}-${pIdx}`)}
          </Fragment>
        ))}
      </p>
    );
  }

  return <div className="space-y-2.5">{blocks}</div>;
}

export function AboutPage() {
  const { appStatus } = useLiveMonitor();
  const { notify } = useToast();
  const [info, setInfo] = useState<AppInfo | null>(null);
  const [loading, setLoading] = useState(true);

  const [updateStatus, setUpdateStatusState] = useState<UpdateStatus | null>(null);
  const setUpdateStatus = useCallback((next: UpdateStatus | null) => {
    setUpdateStatusState(next);
    if (next) {
      window.dispatchEvent(new CustomEvent('blrec:update-status', { detail: next }));
    }
  }, []);
  const [updateLoading, setUpdateLoading] = useState(true);
  const [checkingAction, setCheckingAction] = useState(false);
  const [applyingAction, setApplyingAction] = useState<'now' | 'on_idle' | 'cancel' | null>(null);
  const [savingSettings, setSavingSettings] = useState(false);
  const [notesExpanded, setNotesExpanded] = useState(false);
  const [confirmApplyNow, setConfirmApplyNow] = useState(false);

  const loadUpdateStatus = useCallback(async () => {
    try {
      const data = await api.getUpdateStatus();
      setUpdateStatus(data);
    } catch {
      // ignore transient errors cleanly
    } finally {
      setUpdateLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    api
      .getAppInfo()
      .then((data) => {
        if (!cancelled) setInfo(data);
      })
      .catch(() => {
        // ignore transient or auth errors cleanly
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    api
      .getUpdateStatus()
      .then((data) => {
        if (!cancelled) setUpdateStatus(data);
      })
      .catch(() => {
        // ignore transient or auth errors cleanly
      })
      .finally(() => {
        if (!cancelled) setUpdateLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, []);

  // Poll update status while downloading (2s) or scheduled (10s)
  const currentUpdateState = updateStatus?.state;
  useEffect(() => {
    if (currentUpdateState !== 'downloading' && currentUpdateState !== 'scheduled') {
      return;
    }
    const intervalMs = currentUpdateState === 'downloading' ? 2000 : 10000;
    const timer = window.setInterval(() => {
      void loadUpdateStatus();
    }, intervalMs);
    return () => {
      window.clearInterval(timer);
    };
  }, [currentUpdateState, loadUpdateStatus]);

  // Poll getAppInfo every 2s while applying, and reload once restarted backend responds
  useEffect(() => {
    if (currentUpdateState !== 'applying') {
      return;
    }
    let cancelled = false;
    let sawDisconnect = false;
    const prevPid = info?.pid ?? null;
    const prevVersion = updateStatus?.current_version ?? null;
    let timer: number | undefined;

    const poll = async () => {
      if (cancelled) return;
      try {
        const nextInfo = await api.getAppInfo();
        if (cancelled) return;
        const pidChanged = prevPid !== null && nextInfo.pid !== prevPid;
        const verChanged = prevVersion !== null && nextInfo.version !== prevVersion;
        if (sawDisconnect || pidChanged || verChanged) {
          window.location.reload();
          return;
        }
      } catch {
        sawDisconnect = true;
      }
      if (!cancelled) {
        timer = window.setTimeout(() => {
          void poll();
        }, 2000);
      }
    };

    timer = window.setTimeout(() => {
      void poll();
    }, 2000);

    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [currentUpdateState, info?.pid, updateStatus?.current_version]);

  const handleCheckUpdate = async () => {
    setCheckingAction(true);
    try {
      const data = await api.checkUpdate();
      setUpdateStatus(data);
      if (data.check_error) {
        notify(`檢查更新失敗：${data.check_error}`, 'error');
      } else if (data.update_available && data.latest_version) {
        notify(`發現新版本 v${data.latest_version}`, 'info');
      } else {
        notify('目前已是最新版本', 'success');
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : '檢查更新失敗', 'error');
    } finally {
      setCheckingAction(false);
    }
  };

  const handleApplyUpdate = async (mode: 'now' | 'on_idle') => {
    setApplyingAction(mode);
    try {
      const data = await api.applyUpdate(mode);
      setUpdateStatus(data);
      setConfirmApplyNow(false);
      if (mode === 'now') {
        notify('已下載並驗證更新，即將重啟服務...', 'success');
      } else {
        notify('已預約下播後自動更新，將於所有房間空閒後自動套用並重啟。', 'success');
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : '套用更新失敗', 'error');
      await loadUpdateStatus();
    } finally {
      setApplyingAction(null);
    }
  };

  const handleCancelScheduled = async () => {
    setApplyingAction('cancel');
    try {
      const data = await api.cancelUpdate();
      setUpdateStatus(data);
      notify('已取消預約更新', 'info');
    } catch (err) {
      notify(err instanceof Error ? err.message : '取消預約失敗', 'error');
    } finally {
      setApplyingAction(null);
    }
  };

  const handlePatchUpdateSettings = async (patch: Partial<UpdateSettingsData>) => {
    setSavingSettings(true);
    try {
      const data = await api.patchUpdateSettings(patch);
      setUpdateStatus(data);
      notify('已儲存自動更新設定', 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : '儲存更新設定失敗', 'error');
    } finally {
      setSavingSettings(false);
    }
  };

  const isChecking = checkingAction || Boolean(updateStatus?.checking) || updateStatus?.state === 'checking';
  const isDownloading = updateStatus?.state === 'downloading';
  const isApplying = updateStatus?.state === 'applying';
  const isScheduled = Boolean(updateStatus?.scheduled) || updateStatus?.state === 'scheduled';

  const statusBadge = (() => {
    if (!updateStatus) {
      return {
        label: updateLoading ? '載入中...' : '無法取得狀態',
        color: 'var(--text-muted)',
        bg: 'var(--bg-subtle)',
      };
    }
    if (isApplying) {
      return { label: '套用重啟中', color: 'var(--accent-strong)', bg: 'var(--accent-soft)' };
    }
    if (isDownloading) {
      return { label: '下載中', color: 'var(--accent-strong)', bg: 'var(--accent-soft)' };
    }
    if (isScheduled) {
      return { label: '已預約下播後更新', color: 'var(--warn)', bg: 'var(--warn-soft)' };
    }
    if (updateStatus.update_available && updateStatus.latest_version) {
      return {
        label: `有新版本 v${updateStatus.latest_version}`,
        color: 'var(--accent-strong)',
        bg: 'var(--accent-soft)',
      };
    }
    if (updateStatus.last_checked_at) {
      return { label: '已是最新版本', color: 'var(--ok)', bg: 'var(--ok-soft)' };
    }
    return { label: '尚未檢查', color: 'var(--text-muted)', bg: 'var(--bg-subtle)' };
  })();

  const currentIntervalHours = updateStatus?.settings.check_interval_hours ?? 6;
  const intervalChoices = CHECK_INTERVAL_OPTIONS.includes(
    currentIntervalHours as (typeof CHECK_INTERVAL_OPTIONS)[number]
  )
    ? [...CHECK_INTERVAL_OPTIONS]
    : [...CHECK_INTERVAL_OPTIONS, currentIntervalHours].sort((a, b) => a - b);

  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <div>
        <h1 className="text-lg font-bold tracking-tight">關於 blrec</h1>
        <p className="mt-0.5 text-xs" style={{ color: 'var(--text-muted)' }}>
          本機自訂版專案資訊與程式執行狀態
        </p>
      </div>

      {/* Original Legacy About Info List */}
      <section
        className="rounded-lg border"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <div
          className="border-b px-4 py-3 text-sm font-semibold"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          專案資訊
        </div>
        <dl className="m-0 text-sm">
          <div className="grid grid-cols-1 gap-1 px-4 py-3 sm:grid-cols-[8rem_1fr]">
            <dt className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
              目前版本
            </dt>
            <dd className="font-mono-num m-0 font-semibold">
              {info ? `${info.name} ${info.version}` : loading ? '載入中...' : '—'}
            </dd>
          </div>
          {PROJECT_LINKS.map((item) => (
            <div
              key={item.label}
              className="grid grid-cols-1 gap-1 border-t px-4 py-3 sm:grid-cols-[8rem_1fr]"
              style={{ borderColor: 'var(--border-subtle)' }}
            >
              <dt className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
                {item.label}
              </dt>
              <dd className="m-0">
                <a
                  href={item.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 break-all py-1 text-sm no-underline hover:underline"
                  style={{ color: 'var(--text-primary)' }}
                >
                  <span>{item.text}</span>
                  <ExternalLink
                    aria-hidden="true"
                    className="h-3.5 w-3.5 shrink-0"
                    style={{ color: 'var(--text-muted)' }}
                  />
                </a>
              </dd>
            </div>
          ))}
        </dl>
      </section>

      {/* Version Update Section */}
      <section
        className="rounded-lg border"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <div
          className="flex flex-col gap-3 border-b px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="m-0 text-sm font-semibold">版本更新</h2>
              <span
                className="inline-flex items-center rounded px-2 py-0.5 text-xs font-semibold"
                style={{ color: statusBadge.color, background: statusBadge.bg }}
              >
                {statusBadge.label}
              </span>
            </div>
            <div className="font-mono-num text-xs" style={{ color: 'var(--text-muted)' }}>
              上次檢查：
              {updateStatus?.last_checked_at ? formatTimestamp(updateStatus.last_checked_at) : '尚未檢查'}
            </div>
          </div>

          <button
            type="button"
            disabled={isChecking || isDownloading || isApplying || applyingAction !== null}
            onClick={handleCheckUpdate}
            className="inline-flex min-h-10 w-full shrink-0 items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-55 sm:min-h-0 sm:w-auto"
            style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
          >
            <RefreshCw
              aria-hidden="true"
              className={`h-3.5 w-3.5 ${isChecking ? 'animate-spin' : ''}`}
            />
            <span>{isChecking ? '檢查中...' : '檢查更新'}</span>
          </button>
        </div>

        <div className="space-y-3.5 p-4 text-sm">
          {/* Last result banner */}
          {updateStatus?.last_result && (
            <div
              className="flex items-start gap-2.5 rounded-md border px-3 py-2.5 text-xs"
              style={
                updateStatus.last_result.status === 'applied'
                  ? {
                      borderColor: 'var(--ok)',
                      background: 'var(--ok-soft)',
                      color: 'var(--text-primary)',
                    }
                  : updateStatus.last_result.status === 'rolled_back'
                    ? {
                        borderColor: 'var(--warn)',
                        background: 'var(--warn-soft)',
                        color: 'var(--text-primary)',
                      }
                    : {
                        borderColor: 'var(--danger)',
                        background: 'var(--danger-soft)',
                        color: 'var(--text-primary)',
                      }
              }
            >
              {updateStatus.last_result.status === 'applied' ? (
                <CheckCircle2 aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--ok)' }} />
              ) : updateStatus.last_result.status === 'rolled_back' ? (
                <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--warn)' }} />
              ) : (
                <XCircle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--danger)' }} />
              )}
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="font-semibold">
                  {updateStatus.last_result.status === 'applied'
                    ? '上次更新已成功套用'
                    : updateStatus.last_result.status === 'rolled_back'
                      ? '上次更新啟動失敗，已自動還原至舊版本'
                      : '上次更新套用失敗'}
                  {updateStatus.last_result.from_version && updateStatus.last_result.to_version
                    ? `（v${updateStatus.last_result.from_version} → v${updateStatus.last_result.to_version}）`
                    : ''}
                </div>
                {updateStatus.last_result.message && (
                  <div className="break-words" style={{ color: 'var(--text-secondary)' }}>
                    {updateStatus.last_result.message}
                  </div>
                )}
                {updateStatus.last_result.timestamp && (
                  <div className="font-mono-num" style={{ color: 'var(--text-muted)' }}>
                    {formatLastResultTime(updateStatus.last_result.timestamp)}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Check / apply error */}
          {(updateStatus?.check_error || updateStatus?.error_message) && (
            <div
              className="flex items-start gap-2.5 rounded-md border px-3 py-2.5 text-xs"
              style={{
                borderColor: 'var(--danger)',
                background: 'var(--danger-soft)',
                color: 'var(--text-primary)',
              }}
            >
              <XCircle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--danger)' }} />
              <div className="min-w-0 flex-1 break-words">
                {updateStatus.error_message || updateStatus.check_error}
              </div>
            </div>
          )}

          {/* Watchdog note */}
          {updateStatus && !updateStatus.can_apply && updateStatus.watchdog_note && (
            <div
              className="flex items-start gap-2.5 rounded-md border px-3 py-2.5 text-xs"
              style={{
                borderColor: 'var(--border-strong)',
                background: 'var(--bg-subtle)',
                color: 'var(--text-secondary)',
              }}
            >
              <Info aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--text-muted)' }} />
              <div className="min-w-0 flex-1 break-words">{updateStatus.watchdog_note}</div>
            </div>
          )}

          {/* Available update details */}
          {updateStatus?.update_available && (
            <div
              className="space-y-3 rounded-lg border p-3.5"
              style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
            >
              <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                <div className="min-w-0 space-y-1">
                  <div className="break-words text-sm font-semibold">
                    {updateStatus.release_name || `v${updateStatus.latest_version}`}
                  </div>
                  <div
                    className="font-mono-num flex flex-wrap items-center gap-x-3 gap-y-1 text-xs"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    <span>版本：v{updateStatus.latest_version}</span>
                    {updateStatus.published_at && (
                      <span>發佈時間：{formatPublishedAt(updateStatus.published_at)}</span>
                    )}
                    {updateStatus.asset_size != null && (
                      <span>套件大小：{formatBytes(updateStatus.asset_size)}</span>
                    )}
                  </div>
                </div>

                {updateStatus.release_url && /^https?:\/\//i.test(updateStatus.release_url) && (
                  <a
                    href={updateStatus.release_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex min-h-10 w-full shrink-0 items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium no-underline transition-colors hover:bg-[var(--bg-hover)] sm:min-h-0 sm:w-auto"
                    style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
                  >
                    <span>前往 GitHub 發行頁</span>
                    <ExternalLink aria-hidden="true" className="h-3.5 w-3.5 shrink-0" />
                  </a>
                )}
              </div>

              {/* Release notes (formatted Markdown, safe) */}
              {updateStatus.release_notes && (
                <div
                  className="rounded-md border"
                  style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}
                >
                  <button
                    type="button"
                    onClick={() => setNotesExpanded((v) => !v)}
                    className="flex min-h-10 w-full items-center justify-between px-3 py-2 text-left text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] sm:min-h-0"
                    style={{ color: 'var(--text-secondary)' }}
                  >
                    <span>更新說明</span>
                    {notesExpanded ? (
                      <ChevronUp aria-hidden="true" className="h-4 w-4 shrink-0" />
                    ) : (
                      <ChevronDown aria-hidden="true" className="h-4 w-4 shrink-0" />
                    )}
                  </button>
                  {notesExpanded && (
                    <div
                      className="scroller max-h-80 overflow-y-auto border-t px-3.5 py-3 break-words"
                      style={{
                        borderColor: 'var(--border-subtle)',
                        color: 'var(--text-secondary)',
                      }}
                    >
                      <ReleaseNotesMarkdown content={updateStatus.release_notes} />
                    </div>
                  )}
                </div>
              )}

              {/* Incompatible warning */}
              {!updateStatus.compatible && (
                <div
                  className="flex items-start gap-2.5 rounded-md border px-3 py-2.5 text-xs"
                  style={{
                    borderColor: 'var(--warn)',
                    background: 'var(--warn-soft)',
                    color: 'var(--text-primary)',
                  }}
                >
                  <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--warn)' }} />
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="font-semibold">此版本無法直接原地更新</div>
                    <div className="break-words" style={{ color: 'var(--text-secondary)' }}>
                      {updateStatus.incompatibility_reason ||
                        '此版本新增了本機未安裝的相依套件，請前往 GitHub 發行頁下載完整壓縮包手動更新。'}
                    </div>
                  </div>
                </div>
              )}

              {/* Compatible + watchdog enabled controls */}
              {updateStatus.compatible && updateStatus.can_apply && (
                <div className="space-y-2.5">
                  {isApplying ? (
                    <div
                      className="flex items-center gap-2.5 rounded-md border px-3 py-2.5 text-xs font-medium"
                      style={{
                        borderColor: 'var(--accent-strong)',
                        background: 'var(--accent-soft)',
                        color: 'var(--text-primary)',
                      }}
                    >
                      <RotateCw aria-hidden="true" className="h-4 w-4 shrink-0 animate-spin" style={{ color: 'var(--accent-strong)' }} />
                      <span>正在套用更新並重啟服務，完成後將自動重新載入...</span>
                    </div>
                  ) : isDownloading ? (
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between text-xs">
                        <span className="inline-flex items-center gap-1.5 font-medium">
                          <Download aria-hidden="true" className="h-3.5 w-3.5" />
                          正在下載並驗證更新套件...
                        </span>
                        <span className="font-mono-num font-semibold">
                          {updateStatus.progress_percent}%
                        </span>
                      </div>
                      <div
                        className="h-2 w-full overflow-hidden rounded-full"
                        style={{ background: 'var(--bg-surface)' }}
                      >
                        <div
                          className="h-full rounded-full transition-all"
                          style={{
                            width: `${Math.max(0, Math.min(100, updateStatus.progress_percent))}%`,
                            background: 'var(--accent-strong)',
                          }}
                        />
                      </div>
                    </div>
                  ) : isScheduled ? (
                    <div
                      className="flex flex-col gap-3 rounded-md border px-3 py-2.5 text-xs sm:flex-row sm:items-center sm:justify-between"
                      style={{
                        borderColor: 'var(--warn)',
                        background: 'var(--warn-soft)',
                        color: 'var(--text-primary)',
                      }}
                    >
                      <div className="min-w-0 space-y-1">
                        <div className="flex items-center gap-1.5 font-semibold">
                          <Clock aria-hidden="true" className="h-4 w-4 shrink-0" style={{ color: 'var(--warn)' }} />
                          <span>
                            已預約更新至 v{updateStatus.scheduled_version || updateStatus.latest_version}
                            ，將在所有主播下播且後處理完成後自動套用並重啟
                          </span>
                        </div>
                        <div style={{ color: 'var(--text-secondary)' }}>
                          目前狀態：
                          {updateStatus.all_idle
                            ? '全部空閒，即將進行套用前複查'
                            : `等待空閒中（${updateStatus.busy_reason || '尚有房間錄製或後處理中'}）`}
                        </div>
                      </div>
                      <button
                        type="button"
                        disabled={applyingAction !== null}
                        onClick={handleCancelScheduled}
                        className="min-h-10 w-full shrink-0 rounded-md border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-55 sm:min-h-0 sm:w-auto"
                        style={{
                          borderColor: 'var(--border-strong)',
                          background: 'var(--bg-surface)',
                          color: 'var(--text-primary)',
                        }}
                      >
                        {applyingAction === 'cancel' ? '取消中...' : '取消預約'}
                      </button>
                    </div>
                  ) : (
                    <div className="space-y-2">
                      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                        <button
                          type="button"
                          disabled={!updateStatus.all_idle || applyingAction !== null}
                          onClick={() => setConfirmApplyNow(true)}
                          className="inline-flex min-h-10 w-full items-center justify-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition-opacity disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-0 sm:w-auto"
                          style={{
                            background: 'var(--primary-btn)',
                            color: 'var(--primary-btn-text)',
                          }}
                        >
                          <RotateCw aria-hidden="true" className="h-3.5 w-3.5 shrink-0" />
                          <span>{applyingAction === 'now' ? '準備更新中...' : '立即更新並重啟'}</span>
                        </button>

                        <button
                          type="button"
                          disabled={applyingAction !== null}
                          onClick={() => void handleApplyUpdate('on_idle')}
                          className="inline-flex min-h-10 w-full items-center justify-center gap-1.5 rounded-md border px-3.5 py-2 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-0 sm:w-auto"
                          style={{
                            borderColor: 'var(--border-strong)',
                            background: 'var(--bg-surface)',
                            color: 'var(--text-primary)',
                          }}
                        >
                          <Clock aria-hidden="true" className="h-3.5 w-3.5 shrink-0" />
                          <span>
                            {applyingAction === 'on_idle' ? '排程中...' : '預約下播後自動更新'}
                          </span>
                        </button>
                      </div>

                      {!updateStatus.all_idle && (
                        <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                          目前有房間正在錄製或後處理，無法立即重啟
                          {updateStatus.busy_reason ? `（${updateStatus.busy_reason}）` : ''}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Embedded Auto-Update Settings */}
          <div
            className="space-y-3 border-t pt-3.5"
            style={{ borderColor: 'var(--border-subtle)' }}
          >
            <div className="text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>
              自動更新設定
            </div>

            <div
              className="flex flex-col gap-3 rounded-lg border p-3 sm:flex-row sm:items-center sm:justify-between"
              style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
            >
              <div className="min-w-0">
                <div className="text-sm font-medium">定期自動檢查新版本</div>
                <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                  背景定時向 GitHub Releases 查詢最新版資訊，不影響錄製連線。
                </div>
              </div>
              <div className="flex items-center justify-between gap-3 sm:justify-end">
                <select
                  aria-label="檢查更新間隔"
                  disabled={savingSettings || !updateStatus || !updateStatus.settings.auto_check}
                  value={currentIntervalHours}
                  onChange={(e) =>
                    void handlePatchUpdateSettings({
                      check_interval_hours: Number(e.target.value),
                    })
                  }
                  className="min-h-10 rounded-md border px-2.5 py-1.5 text-xs disabled:opacity-50 sm:min-h-0"
                  style={{
                    borderColor: 'var(--border-strong)',
                    background: 'var(--bg-surface)',
                    color: 'var(--text-primary)',
                  }}
                >
                  {intervalChoices.map((hrs) => (
                    <option key={hrs} value={hrs}>
                      每 {hrs} 小時
                    </option>
                  ))}
                </select>

                <button
                  type="button"
                  role="switch"
                  aria-checked={Boolean(updateStatus?.settings.auto_check)}
                  aria-label="定期自動檢查新版本"
                  disabled={savingSettings || !updateStatus}
                  onClick={() =>
                    updateStatus &&
                    void handlePatchUpdateSettings({
                      auto_check: !updateStatus.settings.auto_check,
                    })
                  }
                  className="app-switch shrink-0 disabled:opacity-50"
                >
                  <span className="app-switch-thumb" />
                </button>
              </div>
            </div>

            <div
              className="flex items-center justify-between gap-3 rounded-lg border p-3"
              style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
            >
              <div className="min-w-0">
                <div className="text-sm font-medium">發現相容新版時自動預約下播更新</div>
                <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                  預設關閉。開啟後僅會先下載排隊，必等所有主播下播且轉檔完成後才自動套用重啟
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={Boolean(updateStatus?.settings.auto_update_on_idle)}
                aria-label="發現相容新版時自動預約下播更新"
                disabled={savingSettings || !updateStatus}
                onClick={() =>
                  updateStatus &&
                  void handlePatchUpdateSettings({
                    auto_update_on_idle: !updateStatus.settings.auto_update_on_idle,
                  })
                }
                className="app-switch shrink-0 disabled:opacity-50"
              >
                <span className="app-switch-thumb" />
              </button>
            </div>
          </div>
        </div>
      </section>

      {/* Live Resource Metrics */}
      <section aria-label="即時資源狀態" className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 sm:gap-3">
        {[
          { label: 'CPU 使用率', value: appStatus ? formatPercent(appStatus.cpu_percent) : '—' },
          { label: '記憶體使用率', value: appStatus ? formatPercent(appStatus.memory_percent) : '—' },
          { label: '執行緒數量', value: appStatus ? String(appStatus.num_threads) : '—' },
        ].map((item, idx) => (
          <div
            key={item.label}
            className={`rounded-lg border p-4 ${idx === 2 ? 'col-span-2 sm:col-span-1' : ''}`}
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
              {item.label}
            </div>
            <div className="font-mono-num mt-1 text-xl font-bold">{item.value}</div>
          </div>
        ))}
      </section>

      {/* Process Execution Info */}
      {info && (
        <section
          className="rounded-lg border p-4"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <h2 className="mb-3 text-sm font-semibold">程序執行資訊</h2>
          <dl className="grid gap-3 text-xs sm:grid-cols-2">
            {[
              ['程序編號 (PID)', String(info.pid)],
              ['父程序編號 (PPID)', String(info.ppid)],
              ['啟動時間', formatTimestamp(info.create_time)],
              ['工作目錄 (CWD)', info.cwd],
            ].map(([label, val]) => (
              <div
                key={label}
                className="rounded border px-3 py-2"
                style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
              >
                <dt style={{ color: 'var(--text-muted)' }}>{label}</dt>
                <dd className="font-mono-num m-0 mt-0.5 break-all font-medium">{val}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      {/* Confirm Immediate Apply Modal */}
      <Modal
        open={confirmApplyNow}
        onClose={() => applyingAction === null && setConfirmApplyNow(false)}
        title={`確認立即更新至 v${updateStatus?.latest_version ?? ''}？`}
        size="sm"
        footer={
          <>
            <button
              type="button"
              disabled={applyingAction !== null}
              onClick={() => setConfirmApplyNow(false)}
              className="min-h-10 flex-1 rounded-md border px-3 py-1.5 text-sm font-medium transition-colors hover:bg-[var(--bg-hover)] sm:min-h-0 sm:flex-none"
              style={{ borderColor: 'var(--border-strong)' }}
            >
              取消
            </button>
            <button
              type="button"
              disabled={applyingAction !== null}
              onClick={() => void handleApplyUpdate('now')}
              className="min-h-10 flex-1 rounded-md px-3.5 py-1.5 text-sm font-semibold transition-opacity disabled:opacity-60 sm:min-h-0 sm:flex-none"
              style={{
                background: 'var(--primary-btn)',
                color: 'var(--primary-btn-text)',
              }}
            >
              {applyingAction === 'now' ? '套用中...' : '確認立即更新並重啟'}
            </button>
          </>
        }
      >
        <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>
          系統將下載並驗證新版本套件，隨後優雅關閉 blrec 並由守護腳本自動套用與重啟。若新版本啟動失敗，守護腳本會自動還原回目前版本。
        </p>
      </Modal>
    </div>
  );
}
