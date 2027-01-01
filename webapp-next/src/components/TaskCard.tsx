import { Link } from 'react-router-dom';
import { Ban, ExternalLink, History, RotateCcw, Scissors, ScrollText } from 'lucide-react';
import { BiliImage } from './BiliImage';
import { isTaskPostprocessing, PostprocessProgress } from './PostprocessProgress';
import { TaskCardMenu } from './TaskCardMenu';
import {
  formatBytes,
  formatDuration,
  formatQualityLabel,
  formatRate,
  formatRunningStatus,
  formatStreamFormat,
} from '../lib/format';
import type { TaskData } from '../types/api';

export interface TaskActionHandlers {
  busyRoomIds: ReadonlySet<number>;
  onToggleMonitor: (task: TaskData) => void;
  onToggleRecorder: (task: TaskData) => void;
  onRefreshRoomInfo: (task: TaskData) => void;
  onCut: (task: TaskData) => void;
  onRequestSkipLive: (task: TaskData) => void;
  onResumeSkippedLive: (task: TaskData) => void;
  onOpenSettings: (task: TaskData) => void;
  onViewLogs: (roomId: number) => void;
  onRemoveImmediate: (task: TaskData) => void;
}

interface TaskCardProps extends TaskActionHandlers {
  task: TaskData;
  variant: 'featured' | 'compact';
}

export function TaskCard({
  task,
  variant,
  busyRoomIds,
  onToggleMonitor,
  onToggleRecorder,
  onRefreshRoomInfo,
  onCut,
  onRequestSkipLive,
  onResumeSkippedLive,
  onOpenSettings,
  onViewLogs,
  onRemoveImmediate,
}: TaskCardProps) {
  const { user_info: user, room_info: room, task_status: st } = task;
  const busy = busyRoomIds.has(room.room_id);
  const isRecording = st.running_status === 'recording';
  const isPostprocessing = isTaskPostprocessing(st);
  const isLive = room.live_status === 1;
  const isStopped = st.running_status === 'stopped' || !st.monitor_enabled;
  const isSkipping = Boolean(st.skipping_current_live) && !isStopped && st.recorder_enabled;
  const isTitleFiltered = Boolean(st.title_filtered) && !isSkipping && !isStopped && st.recorder_enabled;
  const canSkipLive = !isSkipping && !isStopped && st.recorder_enabled && (isLive || isRecording);

  if (variant === 'compact') {
    return (
      <article
        className="flex flex-col justify-between gap-3 rounded-lg border p-3 transition-colors"
        style={{
          background: isStopped ? 'var(--bg-card-stopped)' : 'var(--bg-surface)',
          borderColor: isStopped ? 'var(--border-card-stopped)' : 'var(--border-subtle)',
          boxShadow: isStopped ? 'none' : 'var(--shadow-card)',
        }}
      >
        <div className="flex items-start gap-2.5">
          <Link to={`/tasks/${room.room_id}`} className="shrink-0">
            <BiliImage
              src={user.face}
              alt={`${user.name} 頭像`}
              kind="avatar"
              className={`h-10 w-10 rounded-full object-cover ${isStopped ? 'grayscale opacity-60' : ''}`}
            />
          </Link>
          <div className="min-w-0 flex-1">
            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-1">
                <Link
                  to={`/tasks/${room.room_id}`}
                  className="truncate text-sm font-semibold no-underline hover:underline"
                  style={{ color: isStopped ? 'var(--text-muted)' : 'var(--text-primary)' }}
                >
                  {user.name}
                </Link>
                {isLive && (
                  <a
                    href={`https://live.bilibili.com/${room.room_id}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={(e) => e.stopPropagation()}
                    title="前往 Bilibili 直播間"
                    aria-label={`開啟 ${user.name} 的 Bilibili 直播間`}
                    className="flex h-8 w-8 shrink-0 items-center justify-center rounded transition-colors hover:bg-[var(--bg-hover)] sm:h-6 sm:w-6"
                    style={{ color: 'var(--text-secondary)' }}
                  >
                    <ExternalLink aria-hidden="true" className="h-4 w-4" />
                  </a>
                )}
              </div>
              <span
                className="shrink-0 rounded px-1.5 py-0.5 text-xs font-semibold"
                style={{
                  background: isSkipping || isTitleFiltered
                    ? 'var(--warn-soft)'
                    : isStopped
                      ? 'var(--bg-hover)'
                      : 'transparent',
                  color: isSkipping || isTitleFiltered
                    ? 'var(--warn)'
                    : isStopped
                      ? 'var(--text-muted)'
                      : isLive
                        ? 'var(--live)'
                        : 'var(--ok)',
                }}
                title={
                  isSkipping
                    ? '下次開播／重推流自動恢復錄製'
                    : isTitleFiltered
                      ? (st.matched_title_filter
                          ? `因標題規則跳過錄製（改標題後自動開始）· 命中規則：${st.matched_title_filter}`
                          : '因標題規則跳過錄製（改標題後自動開始）')
                      : undefined
                }
              >
                {isSkipping
                  ? '本場已跳過'
                  : isTitleFiltered
                    ? '標題已跳過'
                    : isStopped
                      ? '已停止'
                      : isLive
                        ? '直播中・未錄'
                        : formatRunningStatus(st.running_status)}
              </span>
            </div>
            <p
              className="mt-0.5 truncate text-xs"
              style={{ color: isStopped ? 'var(--text-muted)' : 'var(--text-secondary)' }}
              title={room.title}
            >
              {room.title || '（無標題）'}
            </p>
            <div
              className="mt-1 flex flex-wrap items-center gap-x-2 text-xs"
              style={{ color: 'var(--text-muted)' }}
            >
              <span className="font-mono-num">#{room.room_id}</span>
              <span>{room.area_name || room.parent_area_name}</span>
              {(isSkipping || isTitleFiltered) && isLive && (
                <span
                  className="font-mono-num"
                  style={{ color: 'var(--text-secondary)' }}
                  title="背景持續寫入內部彈幕檔"
                >
                  · 彈幕 {st.danmu_total.toLocaleString()} 條
                </span>
              )}
            </div>
          </div>
        </div>

        {isPostprocessing && <PostprocessProgress status={st} />}

        {/* Footer: Recorder switch on left; Logs + Three-dots menu on right */}
        <div
          className="flex items-center justify-between gap-1.5 border-t pt-2.5"
          style={{ borderColor: isStopped ? 'var(--border-card-stopped)' : 'var(--border-subtle)' }}
        >
          <div className="flex min-w-0 flex-1 flex-nowrap items-center gap-1 overflow-hidden">
            <div className="flex shrink-0 items-center gap-1 whitespace-nowrap">
              <button
                type="button"
                role="switch"
                aria-checked={st.recorder_enabled}
                aria-label={`${user.name} 錄製開關`}
                disabled={busy}
                onClick={() => onToggleRecorder(task)}
                title={st.recorder_enabled ? '點擊關閉自動錄製' : '點擊開啟自動錄製'}
                className="app-switch app-switch-live disabled:opacity-50"
              >
                <span className="app-switch-thumb" />
              </button>
              <span
                className="text-xs font-medium"
                style={{ color: isStopped ? 'var(--text-muted)' : 'var(--text-secondary)' }}
              >
                錄製
              </span>
            </div>

            {isSkipping ? (
              <div
                className="inline-flex min-w-0 items-center gap-1 rounded-md border px-1 py-0.5 sm:h-6"
                style={{
                  background: 'var(--warn-soft)',
                  borderColor: 'rgba(245, 158, 11, 0.32)',
                  color: 'var(--warn)',
                }}
                title={
                  st.skip_auto_resume_on_title_change
                    ? '本場已跳過，改標題或下次開播／重推流自動恢復（點擊「恢復錄製」立即恢復）'
                    : '本場已跳過，下次開播／重推流自動恢復（點擊「恢復錄製」立即恢復）'
                }
              >
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onResumeSkippedLive(task)}
                  className="inline-flex shrink-0 items-center gap-0.5 whitespace-nowrap rounded px-1.5 py-0.5 text-[11px] font-semibold transition-colors hover:brightness-110 disabled:opacity-50"
                  style={{
                    background: 'rgba(245, 158, 11, 0.22)',
                    color: 'var(--warn)',
                  }}
                >
                  <RotateCcw aria-hidden="true" className="h-3 w-3" />
                  恢復錄製
                </button>
                <span className="whitespace-nowrap pr-0.5 text-[11px] font-medium">
                  {st.skip_auto_resume_on_title_change
                    ? '改題/開播恢復'
                    : '下次開播恢復'}
                </span>
              </div>
            ) : isTitleFiltered ? (
              <div
                className="inline-flex min-w-0 items-center gap-1 rounded-md border px-1 py-0.5 sm:h-6"
                style={{
                  background: 'var(--warn-soft)',
                  borderColor: 'rgba(245, 158, 11, 0.32)',
                  color: 'var(--warn)',
                }}
                title={
                  st.matched_title_filter
                    ? `因標題規則跳過・改標題後自動開始（命中：${st.matched_title_filter}）`
                    : '因標題規則跳過・改標題後自動開始'
                }
              >
                {canSkipLive && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onRequestSkipLive(task)}
                    title="跳過本場直播並刪除已錄半成品，下次開播自動恢復"
                    className="inline-flex shrink-0 items-center gap-0.5 whitespace-nowrap rounded px-1.5 py-0.5 text-[11px] font-semibold transition-colors hover:brightness-110 disabled:opacity-50"
                    style={{
                      background: 'rgba(239, 68, 68, 0.14)',
                      color: 'var(--danger)',
                    }}
                  >
                    <Ban aria-hidden="true" className="h-3 w-3" />
                    本場不錄
                  </button>
                )}
                <span className="whitespace-nowrap px-0.5 text-[11px] font-medium">
                  標題規則跳過
                </span>
              </div>
            ) : (
              canSkipLive && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onRequestSkipLive(task)}
                  title="跳過本場直播並刪除已錄半成品，下次開播自動恢復"
                  className="flex h-8 shrink-0 items-center gap-1 whitespace-nowrap rounded border px-1.5 text-xs font-medium transition-colors hover:bg-[var(--danger-soft)] disabled:opacity-50 sm:h-6"
                  style={{ borderColor: 'var(--border-strong)', color: 'var(--danger)' }}
                >
                  <Ban aria-hidden="true" className="h-3 w-3" />
                  本場不錄
                </button>
              )
            )}
          </div>

          <div className="flex shrink-0 items-center">
            <button
              type="button"
              onClick={() => onViewLogs(room.room_id)}
              title="查看該房日誌"
              aria-label={`查看 ${user.name} 日誌`}
              className="flex h-9 w-9 items-center justify-center rounded transition-colors hover:bg-[var(--bg-hover)] sm:h-6 sm:w-6"
              style={{ color: 'var(--text-secondary)' }}
            >
              <ScrollText aria-hidden="true" className="h-4 w-4" />
            </button>
            <Link
              to={`/history/streamer/${room.room_id}`}
              title="查看該主播歷史紀錄"
              aria-label={`查看 ${user.name} 歷史紀錄`}
              className="flex h-9 w-9 items-center justify-center rounded no-underline transition-colors hover:bg-[var(--bg-hover)] sm:h-6 sm:w-6"
              style={{ color: 'var(--text-secondary)' }}
            >
              <History aria-hidden="true" className="h-4 w-4" />
            </Link>
            <TaskCardMenu
              task={task}
              busy={busy}
              compact
              onToggleMonitor={onToggleMonitor}
              onRefreshRoomInfo={onRefreshRoomInfo}
              onOpenSettings={onOpenSettings}
              onRemoveImmediate={onRemoveImmediate}
            />
          </div>
        </div>
      </article>
    );
  }

  /* Featured Card: Recording or Postprocessing */
  const statusColor = isRecording ? 'var(--live)' : 'var(--warn)';

  return (
    <article
      className="flex flex-col rounded-lg border"
      style={{
        background: 'var(--bg-surface)',
        borderColor: 'var(--border-subtle)',
        borderLeftWidth: '3px',
        borderLeftColor: statusColor,
        boxShadow: 'var(--shadow-card)',
      }}
    >
      {/* Top Row: Cover + Identity (no badge blocking cover, enlarged title > streamer name, no CDN host) */}
      <div className="flex items-start gap-3 p-3 sm:p-3.5 sm:pb-3">
        <Link
          to={`/tasks/${room.room_id}`}
          className="relative aspect-video w-32 shrink-0 self-start overflow-hidden rounded sm:w-40"
          style={{ background: 'var(--bg-subtle)' }}
        >
          <BiliImage
            src={room.cover}
            alt={`${user.name} 直播封面`}
            kind="cover"
            className="h-full w-full object-cover"
          />
        </Link>

        <div className="flex min-w-0 flex-1 flex-col justify-start">
          <div>
            <div className="flex items-center gap-2">
              <BiliImage
                src={user.face}
                alt={`${user.name} 頭像`}
                kind="avatar"
                className="h-6 w-6 shrink-0 rounded-full object-cover"
              />
              <Link
                to={`/tasks/${room.room_id}`}
                className="truncate text-sm font-semibold no-underline hover:underline"
                style={{ color: 'var(--text-secondary)' }}
              >
                {user.name}
              </Link>
              {isLive && (
                <a
                  href={`https://live.bilibili.com/${room.room_id}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={(e) => e.stopPropagation()}
                  title="前往 Bilibili 直播間"
                  aria-label={`開啟 ${user.name} 的 Bilibili 直播間`}
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded transition-colors hover:bg-[var(--bg-hover)] sm:h-6 sm:w-6"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  <ExternalLink aria-hidden="true" className="h-4 w-4" />
                </a>
              )}
            </div>
            <p
              className="mt-1 line-clamp-2 text-[15px] font-bold leading-snug sm:text-base"
              style={{ color: 'var(--text-primary)' }}
              title={room.title}
            >
              {room.title}
            </p>
          </div>

          <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs" style={{ color: 'var(--text-muted)' }}>
            <span className="font-mono-num">#{room.room_id}</span>
            {st.real_quality_number && (
              <span
                className={
                  st.is_transcoded
                    ? 'rounded px-1.5 py-0.5 font-semibold'
                    : 'font-semibold'
                }
                style={
                  st.is_transcoded
                    ? { background: 'var(--warn-soft)', color: 'var(--warn)' }
                    : { color: 'var(--text-primary)' }
                }
                title={st.is_transcoded ? 'Bilibili 二壓轉碼串流' : undefined}
              >
                {formatQualityLabel(st.real_quality_number, st.is_transcoded)}
              </span>
            )}
            {st.real_stream_format && (
              <span className="font-mono-num font-medium" style={{ color: 'var(--text-secondary)' }}>
                {formatStreamFormat(st.real_stream_format)}
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Telemetry Row */}
      <div
        className="grid grid-cols-2 gap-x-3 gap-y-2 border-t px-3 py-2.5 text-center sm:grid-cols-4 sm:gap-2 sm:px-3.5"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <div>
          <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
            時長
          </div>
          <div className="font-mono-num mt-0.5 text-xs font-semibold sm:text-sm">
            {formatDuration(st.rec_elapsed)}
          </div>
        </div>
        <div>
          <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
            寫入
          </div>
          <div className="font-mono-num mt-0.5 text-xs font-semibold sm:text-sm">
            {formatRate(st.rec_rate)}
          </div>
        </div>
        <div>
          <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
            大小
          </div>
          <div className="font-mono-num mt-0.5 text-xs font-semibold sm:text-sm">
            {formatBytes(st.rec_total)}
          </div>
        </div>
        <div>
          <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
            彈幕
          </div>
          <div className="font-mono-num mt-0.5 text-xs font-semibold sm:text-sm">
            {st.danmu_total.toLocaleString()}
          </div>
        </div>
      </div>

      {/* Real Postprocessing Progress */}
      {isPostprocessing && (
        <div className="border-t px-3 py-2.5 sm:px-3.5" style={{ borderColor: 'var(--border-subtle)' }}>
          <PostprocessProgress status={st} />
        </div>
      )}

      {/* Action Footer */}
      <div
        className="flex flex-col gap-2 border-t px-3 py-2 sm:flex-row sm:items-center sm:justify-between sm:px-3.5"
        style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
      >
        <div className="flex w-full flex-wrap items-center justify-between gap-2 sm:w-auto sm:justify-start sm:gap-3">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              role="switch"
              aria-checked={st.recorder_enabled}
              aria-label={`${user.name} 錄製開關`}
              disabled={busy}
              onClick={() => onToggleRecorder(task)}
              title={st.recorder_enabled ? '點擊關閉錄製' : '點擊開啟錄製'}
              className="app-switch app-switch-live disabled:opacity-50"
            >
              <span className="app-switch-thumb" />
            </button>
            <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
              錄製
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {isRecording && (
              <button
                type="button"
                disabled={busy}
                onClick={() => onCut(task)}
                title="手動立即分段"
                className="flex h-9 items-center gap-1 rounded border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:h-7 sm:px-2"
                style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
              >
                <Scissors aria-hidden="true" className="h-3.5 w-3.5" />
                分段
              </button>
            )}

            {isSkipping ? (
              <div
                className="inline-flex flex-wrap items-center gap-1.5 rounded-md border px-1.5 py-1 sm:h-7 sm:py-0.5"
                style={{
                  background: 'var(--warn-soft)',
                  borderColor: 'rgba(245, 158, 11, 0.32)',
                  color: 'var(--warn)',
                }}
                title={
                  st.skip_auto_resume_on_title_change
                    ? '本場已跳過，改標題或下次開播／重推流自動恢復（點擊「恢復錄製」立即恢復）'
                    : '本場已跳過，下次開播／重推流自動恢復（點擊「恢復錄製」立即恢復）'
                }
              >
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onResumeSkippedLive(task)}
                  className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded px-2 py-0.5 text-xs font-semibold transition-colors hover:brightness-110 disabled:opacity-50"
                  style={{
                    background: 'rgba(245, 158, 11, 0.22)',
                    color: 'var(--warn)',
                  }}
                >
                  <RotateCcw aria-hidden="true" className="h-3.5 w-3.5" />
                  恢復錄製
                </button>
                <span className="pr-0.5 text-[11px] font-medium">
                  {st.skip_auto_resume_on_title_change
                    ? '改標題或下次開播自動恢復'
                    : '下次開播自動恢復'}
                </span>
              </div>
            ) : isTitleFiltered ? (
              <div
                className="inline-flex flex-wrap items-center gap-1.5 rounded-md border px-1.5 py-1 sm:h-7 sm:py-0.5"
                style={{
                  background: 'var(--warn-soft)',
                  borderColor: 'rgba(245, 158, 11, 0.32)',
                  color: 'var(--warn)',
                }}
                title={
                  st.matched_title_filter
                    ? `因標題規則跳過・改標題後自動開始（命中：${st.matched_title_filter}）`
                    : '因標題規則跳過・改標題後自動開始'
                }
              >
                {canSkipLive && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onRequestSkipLive(task)}
                    title="停止本場錄製並刪除半成品，下次開播自動恢復"
                    className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded px-2 py-0.5 text-xs font-semibold transition-colors hover:brightness-110 disabled:opacity-50"
                    style={{
                      background: 'rgba(239, 68, 68, 0.14)',
                      color: 'var(--danger)',
                    }}
                  >
                    <Ban aria-hidden="true" className="h-3.5 w-3.5" />
                    本場不錄
                  </button>
                )}
                <span className="px-0.5 text-[11px] font-medium">
                  因標題規則跳過・改標題後自動開始
                </span>
              </div>
            ) : (
              canSkipLive && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onRequestSkipLive(task)}
                  title="停止本場錄製並刪除半成品，下次開播自動恢復"
                  className="flex h-9 items-center gap-1 rounded border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--danger-soft)] disabled:opacity-50 sm:h-7 sm:px-2"
                  style={{ borderColor: 'var(--border-strong)', color: 'var(--danger)' }}
                >
                  <Ban aria-hidden="true" className="h-3.5 w-3.5" />
                  本場不錄
                </button>
              )
            )}
          </div>
        </div>

        <div className="flex w-full shrink-0 items-center justify-between gap-1 border-t border-[var(--border-subtle)] pt-2 sm:w-auto sm:justify-end sm:border-t-0 sm:pt-0">
          <button
            type="button"
            onClick={() => onViewLogs(room.room_id)}
            title="查看該房即時日誌"
            aria-label={`查看 ${user.name} 日誌`}
            className="flex h-9 items-center gap-1 rounded px-2 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] sm:h-7"
            style={{ color: 'var(--text-secondary)' }}
          >
            <ScrollText aria-hidden="true" className="h-3.5 w-3.5" />
            日誌
          </button>
          <Link
            to={`/history/streamer/${room.room_id}`}
            title={`查看 ${user.name} 專屬歷史紀錄`}
            aria-label={`查看 ${user.name} 歷史紀錄`}
            className="flex h-9 items-center gap-1 rounded px-2 text-xs font-medium no-underline transition-colors hover:bg-[var(--bg-hover)] sm:h-7"
            style={{ color: 'var(--text-secondary)' }}
          >
            <History aria-hidden="true" className="h-3.5 w-3.5" />
            歷史
          </Link>
          <TaskCardMenu
            task={task}
            busy={busy}
            onToggleMonitor={onToggleMonitor}
            onRefreshRoomInfo={onRefreshRoomInfo}
            onOpenSettings={onOpenSettings}
            onRemoveImmediate={onRemoveImmediate}
          />
        </div>
      </div>
    </article>
  );
}
