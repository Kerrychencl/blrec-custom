import { Link } from 'react-router-dom';
import { Ban, ExternalLink, History, RotateCcw, Scissors, ScrollText } from 'lucide-react';
import { BiliImage } from './BiliImage';
import { isTaskPostprocessing, PostprocessProgress } from './PostprocessProgress';
import type { TaskActionHandlers } from './TaskCard';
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

interface TaskTableProps extends TaskActionHandlers {
  tasks: TaskData[];
}

export function TaskTable({
  tasks,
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
}: TaskTableProps) {
  return (
    <div



      className="w-full"
    >
      <div className="space-y-2.5 md:hidden">
        {tasks.map((task) => {
          const { user_info: user, room_info: room, task_status: st } = task;
          const busy = busyRoomIds.has(room.room_id);
          const isRecording = st.running_status === 'recording';
          const isPost = isTaskPostprocessing(st);
          const isLive = room.live_status === 1;
          const isStopped = st.running_status === 'stopped' || !st.monitor_enabled;
          const isSkipping = Boolean(st.skipping_current_live) && !isStopped && st.recorder_enabled;
          const isTitleFiltered = Boolean(st.title_filtered) && !isSkipping && !isStopped && st.recorder_enabled;
          const canSkipLive = !isSkipping && !isStopped && st.recorder_enabled && (isLive || isRecording);

          return (
            <article
              key={room.room_id}
              className="space-y-2.5 rounded-lg border p-3"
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
                    className={`h-9 w-9 rounded-full object-cover ${isStopped ? 'grayscale opacity-60' : ''}`}
                  />
                </Link>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-1.5">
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
                          className="flex h-7 w-7 shrink-0 items-center justify-center rounded transition-colors hover:bg-[var(--bg-hover)] sm:h-6 sm:w-6"
                          style={{ color: 'var(--text-secondary)' }}
                        >
                          <ExternalLink aria-hidden="true" className="h-3.5 w-3.5" />
                        </a>
                      )}
                      <span className="font-mono-num shrink-0 text-xs" style={{ color: 'var(--text-muted)' }}>
                        #{room.room_id}
                      </span>
                    </div>
                    <span
                      className="inline-flex shrink-0 items-center gap-1 text-xs font-semibold"
                      style={{
                        color: isSkipping || isTitleFiltered
                          ? 'var(--warn)'
                          : isRecording
                            ? 'var(--live)'
                            : isPost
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
                      <span className="h-2 w-2 rounded-full" style={{ background: 'currentColor' }} />
                      {isSkipping
                        ? '本場已跳過'
                        : isTitleFiltered
                          ? '標題已跳過'
                          : isStopped
                            ? '已停止'
                            : isRecording || isPost
                              ? formatRunningStatus(st.running_status)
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
                    {room.title || '—'}
                  </p>
                </div>
              </div>

              {isPost && <PostprocessProgress status={st} />}

              <div
                className="grid grid-cols-2 gap-2 rounded-md p-2 text-xs"
                style={{ background: 'var(--bg-subtle)' }}
              >
                <div>
                  <span style={{ color: 'var(--text-muted)' }}>時長：</span>
                  <span className="font-mono-num font-medium">
                    {st.rec_elapsed > 0 ? formatDuration(st.rec_elapsed) : '—'}
                  </span>
                </div>
                <div>
                  <span style={{ color: 'var(--text-muted)' }}>寫入：</span>
                  <span
                    className="font-mono-num font-medium"
                    style={{ color: st.rec_rate > 0 ? 'var(--text-primary)' : 'var(--text-muted)' }}
                  >
                    {st.rec_rate > 0 ? formatRate(st.rec_rate) : '—'}
                  </span>
                </div>
                <div>
                  <span style={{ color: 'var(--text-muted)' }}>大小：</span>
                  <span className="font-mono-num font-medium">
                    {st.rec_total > 0 ? formatBytes(st.rec_total) : '—'}
                  </span>
                </div>
                <div>
                  <span style={{ color: 'var(--text-muted)' }}>彈幕：</span>
                  <span className="font-mono-num font-medium">
                    {st.danmu_total > 0 ? st.danmu_total.toLocaleString() : '—'}
                  </span>
                </div>
              </div>

              <div className="space-y-1 text-xs">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span style={{ color: 'var(--text-muted)' }}>格式 / 畫質：</span>
                  {st.real_stream_format || st.real_quality_number ? (
                    <>
                      <span className="font-mono-num font-semibold">
                        {formatStreamFormat(st.real_stream_format)}
                      </span>
                      <span
                        className={st.is_transcoded ? 'rounded px-1.5 py-0.5 font-semibold' : undefined}
                        style={
                          st.is_transcoded
                            ? { background: 'var(--warn-soft)', color: 'var(--warn)' }
                            : { color: 'var(--text-secondary)' }
                        }
                        title={st.is_transcoded ? 'Bilibili 二壓轉碼串流' : undefined}
                      >
                        {formatQualityLabel(st.real_quality_number, st.is_transcoded)}
                      </span>
                    </>
                  ) : (
                    <span style={{ color: 'var(--text-muted)' }}>—</span>
                  )}
                </div>
                <div className="flex items-start gap-1.5">
                  <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>
                    線路：
                  </span>
                  <span
                    className="font-mono-num min-w-0 break-all"
                    style={{ color: st.stream_host ? 'var(--text-secondary)' : 'var(--text-muted)' }}
                  >
                    {st.stream_host || '—'}
                  </span>
                </div>
              </div>

              <div
                className="flex flex-col gap-2 border-t pt-2.5 sm:flex-row sm:items-center sm:justify-between"
                style={{ borderColor: isStopped ? 'var(--border-card-stopped)' : 'var(--border-subtle)' }}
              >
                <div className="flex w-full flex-wrap items-center justify-between gap-2 sm:w-auto sm:justify-start sm:gap-2.5">
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      role="switch"
                      aria-checked={st.recorder_enabled}
                      disabled={busy}
                      onClick={() => onToggleRecorder(task)}
                      title={st.recorder_enabled ? '錄製已開啟（點擊關閉）' : '錄製已關閉（點擊開啟）'}
                      aria-label={`${user.name} 錄製開關`}
                      className="app-switch app-switch-live disabled:opacity-50"
                    >
                      <span className="app-switch-thumb" />
                    </button>
                    <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                      錄製
                    </span>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={busy || !isRecording}
                      onClick={() => onCut(task)}
                      title="手動分段"
                      aria-label={`手動分段 ${user.name}`}
                      className="flex min-h-[38px] items-center gap-1 rounded border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-35"
                      style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
                    >
                      <Scissors aria-hidden="true" className="h-3.5 w-3.5" />
                      分段
                    </button>

                    {isSkipping ? (
                      <div
                        className="inline-flex flex-wrap items-center gap-1.5 rounded-md border px-1.5 py-1"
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
                          className="inline-flex min-h-[30px] shrink-0 items-center gap-1 rounded px-2 text-xs font-semibold transition-colors hover:brightness-110 disabled:opacity-50"
                          style={{
                            background: 'rgba(245, 158, 11, 0.22)',
                            color: 'var(--warn)',
                          }}
                        >
                          <RotateCcw aria-hidden="true" className="h-3.5 w-3.5" />
                          恢復錄製
                        </button>
                        <span className="px-0.5 text-[11px] font-medium">
                          {st.skip_auto_resume_on_title_change
                            ? '改標題或下次開播／重推流自動恢復'
                            : '下次開播／重推流自動恢復'}
                        </span>
                      </div>
                    ) : isTitleFiltered ? (
                      <div
                        className="inline-flex flex-wrap items-center gap-1.5 rounded-md border px-1.5 py-1"
                        style={{
                          background: 'var(--warn-soft)',
                          borderColor: 'rgba(245, 158, 11, 0.32)',
                          color: 'var(--warn)',
                        }}
                        title={st.matched_title_filter ?? undefined}
                      >
                        {canSkipLive && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => onRequestSkipLive(task)}
                            className="inline-flex min-h-[30px] shrink-0 items-center gap-1 rounded px-2 text-xs font-semibold transition-colors hover:brightness-110 disabled:opacity-50"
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
                          className="flex min-h-[38px] items-center gap-1 rounded border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--danger-soft)] disabled:opacity-50"
                          style={{ borderColor: 'var(--border-strong)', color: 'var(--danger)' }}
                        >
                          <Ban aria-hidden="true" className="h-3.5 w-3.5" />
                          本場不錄
                        </button>
                      )
                    )}
                  </div>
                </div>

                <div className="flex w-full items-center justify-between gap-1 border-t border-[var(--border-subtle)] pt-2 sm:w-auto sm:justify-end sm:border-t-0 sm:pt-0">
                  <button
                    type="button"
                    onClick={() => onViewLogs(room.room_id)}
                    title="查看該房日誌"
                    aria-label={`查看 ${user.name} 日誌`}
                    className="flex h-10 w-10 items-center justify-center rounded transition-colors hover:bg-[var(--bg-hover)]"
                    style={{ color: 'var(--text-secondary)' }}
                  >
                    <ScrollText aria-hidden="true" className="h-4 w-4" />
                  </button>
                  <Link
                    to={`/history/streamer/${room.room_id}`}
                    title="查看該主播歷史紀錄"
                    aria-label={`查看 ${user.name} 歷史紀錄`}
                    className="flex h-10 w-10 items-center justify-center rounded no-underline transition-colors hover:bg-[var(--bg-hover)]"
                    style={{ color: 'var(--text-secondary)' }}
                  >
                    <History aria-hidden="true" className="h-4 w-4" />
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
        })}
      </div>

      <div
        tabIndex={0}
        role="region"
        aria-label="房間監控精簡清單"
        className="table-wrapper scroller hidden md:block"
      >
        <table className="data-table responsive-stack">
        <caption className="visually-hidden">所有監控房間即時狀態與串流線路清單</caption>
        <thead>
          <tr>
            <th scope="col">主播 / 房間</th>
            <th scope="col">狀態</th>
            <th scope="col">時長</th>
            <th scope="col">寫入速度</th>
            <th scope="col">檔案大小</th>
            <th scope="col">彈幕</th>
            <th scope="col">格式 / 畫質</th>
            <th scope="col">串流線路主機</th>
            <th scope="col" className="text-right">
              操作
            </th>
          </tr>
        </thead>
        <tbody>
          {tasks.map((task) => {
            const { user_info: user, room_info: room, task_status: st } = task;
            const busy = busyRoomIds.has(room.room_id);
            const isRecording = st.running_status === 'recording';
            const isPost = isTaskPostprocessing(st);
            const isLive = room.live_status === 1;
            const isStopped = st.running_status === 'stopped' || !st.monitor_enabled;
            const isSkipping = Boolean(st.skipping_current_live) && !isStopped && st.recorder_enabled;
            const isTitleFiltered = Boolean(st.title_filtered) && !isSkipping && !isStopped && st.recorder_enabled;
            const canSkipLive = !isSkipping && !isStopped && st.recorder_enabled && (isLive || isRecording);

            return (
              <tr
                key={room.room_id}
                style={{
                  background: isStopped ? 'var(--bg-card-stopped)' : undefined,
                }}
              >
                <th scope="row" className="font-normal">
                  <div className="flex items-center gap-2.5">
                    <Link to={`/tasks/${room.room_id}`} className="shrink-0">
                      <BiliImage
                        src={user.face}
                        alt={`${user.name} 頭像`}
                        kind="avatar"
                        className={`h-8 w-8 rounded-full object-cover ${isStopped ? 'grayscale opacity-60' : ''}`}
                      />
                    </Link>
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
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
                            className="flex h-6 w-6 shrink-0 items-center justify-center rounded transition-colors hover:bg-[var(--bg-hover)]"
                            style={{ color: 'var(--text-secondary)' }}
                          >
                            <ExternalLink aria-hidden="true" className="h-3.5 w-3.5" />
                          </a>
                        )}
                        <span className="font-mono-num text-xs" style={{ color: 'var(--text-muted)' }}>
                          #{room.room_id}
                        </span>
                      </div>
                      <div
                        className="max-w-[16rem] truncate text-xs"
                        style={{ color: isStopped ? 'var(--text-muted)' : 'var(--text-secondary)' }}
                        title={room.title}
                      >
                        {room.title || '—'}
                      </div>
                    </div>
                  </div>
                </th>

                <td data-label="狀態" className="whitespace-nowrap text-xs">
                  <div className="inline-flex flex-col gap-1">
                    <span
                      className="inline-flex items-center gap-1.5 font-semibold"
                      style={{
                        color: isSkipping || isTitleFiltered
                          ? 'var(--warn)'
                          : isRecording
                            ? 'var(--live)'
                            : isPost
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
                      <span
                        className="h-2 w-2 rounded-full"
                        style={{ background: 'currentColor' }}
                      />
                      {isSkipping
                        ? '本場已跳過'
                        : isTitleFiltered
                          ? '標題已跳過'
                          : isStopped
                            ? '已停止'
                            : isRecording || isPost
                              ? formatRunningStatus(st.running_status)
                              : isLive
                                ? '直播中・未錄'
                                : formatRunningStatus(st.running_status)}
                    </span>
                    {isPost && <PostprocessProgress status={st} compact />}
                  </div>
                </td>

                <td data-label="時長" className="font-mono-num whitespace-nowrap text-xs">
                  {st.rec_elapsed > 0 ? formatDuration(st.rec_elapsed) : '—'}
                </td>

                <td
                  data-label="寫入速度"
                  className="font-mono-num whitespace-nowrap text-xs font-medium"
                  style={{ color: st.rec_rate > 0 ? 'var(--text-primary)' : 'var(--text-muted)' }}
                >
                  {st.rec_rate > 0 ? formatRate(st.rec_rate) : '—'}
                </td>

                <td data-label="檔案大小" className="font-mono-num whitespace-nowrap text-xs">
                  {st.rec_total > 0 ? formatBytes(st.rec_total) : '—'}
                </td>

                <td data-label="彈幕" className="font-mono-num whitespace-nowrap text-xs">
                  {st.danmu_total > 0 ? st.danmu_total.toLocaleString() : '—'}
                </td>

                <td data-label="格式 / 畫質" className="whitespace-nowrap text-xs">
                  {st.real_stream_format || st.real_quality_number ? (
                    <div className="flex items-center gap-1.5">
                      <span className="font-mono-num font-semibold">
                        {formatStreamFormat(st.real_stream_format)}
                      </span>
                      <span
                        className={st.is_transcoded ? 'rounded px-1.5 py-0.5 font-semibold' : undefined}
                        style={
                          st.is_transcoded
                            ? { background: 'var(--warn-soft)', color: 'var(--warn)' }
                            : { color: 'var(--text-secondary)' }
                        }
                        title={st.is_transcoded ? 'Bilibili 二壓轉碼串流' : undefined}
                      >
                        {formatQualityLabel(st.real_quality_number, st.is_transcoded)}
                      </span>
                    </div>
                  ) : (
                    <span style={{ color: 'var(--text-muted)' }}>—</span>
                  )}
                </td>

                <td data-label="串流線路主機" className="max-w-[18rem]">
                  {st.stream_host ? (
                    <span
                      className="font-mono-num block truncate text-xs"
                      style={{ color: 'var(--text-secondary)' }}
                      title={st.stream_host}
                    >
                      {st.stream_host}
                    </span>
                  ) : (
                    <span className="text-xs" style={{ color: 'var(--text-muted)' }}>
                      —
                    </span>
                  )}
                </td>

                <td data-label="操作" className="whitespace-nowrap text-right">
                  <div className="inline-flex items-center justify-end gap-1.5">
                    <button
                      type="button"
                      role="switch"
                      aria-checked={st.recorder_enabled}
                      disabled={busy}
                      onClick={() => onToggleRecorder(task)}
                      title={st.recorder_enabled ? '錄製已開啟（點擊關閉）' : '錄製已關閉（點擊開啟）'}
                      aria-label={`${user.name} 錄製開關`}
                      className="app-switch app-switch-live disabled:opacity-50"
                    >
                      <span className="app-switch-thumb" />
                    </button>

                    {isSkipping ? (
                      <div
                        className="inline-flex h-7 items-center gap-1 rounded-md border px-1 py-0.5"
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
                          className="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-semibold transition-colors hover:brightness-110 disabled:opacity-50"
                          style={{
                            background: 'rgba(245, 158, 11, 0.22)',
                            color: 'var(--warn)',
                          }}
                        >
                          <RotateCcw aria-hidden="true" className="h-3 w-3" />
                          恢復錄製
                        </button>
                        <span className="whitespace-nowrap px-0.5 text-[11px] font-medium">
                          {st.skip_auto_resume_on_title_change
                            ? '改標題／下次開播恢復'
                            : '下次開播自動恢復'}
                        </span>
                      </div>
                    ) : isTitleFiltered ? (
                      <div
                        className="inline-flex h-7 items-center gap-1 rounded-md border px-1 py-0.5"
                        style={{
                          background: 'var(--warn-soft)',
                          borderColor: 'rgba(245, 158, 11, 0.32)',
                          color: 'var(--warn)',
                        }}
                        title={st.matched_title_filter ?? undefined}
                      >
                        {canSkipLive && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => onRequestSkipLive(task)}
                            title="停止本場錄製並刪除半成品，下次開播自動恢復"
                            className="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-semibold transition-colors hover:brightness-110 disabled:opacity-50"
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
                          改標題後自動開始
                        </span>
                      </div>
                    ) : (
                      canSkipLive && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => onRequestSkipLive(task)}
                          title="停止本場錄製並刪除半成品，下次開播自動恢復"
                          className="inline-flex h-7 items-center gap-1 rounded border px-2 text-xs font-medium transition-colors hover:bg-[var(--danger-soft)] disabled:opacity-50"
                          style={{ borderColor: 'var(--border-strong)', color: 'var(--danger)' }}
                        >
                          <Ban aria-hidden="true" className="h-3 w-3" />
                          本場不錄
                        </button>
                      )
                    )}

                    <button
                      type="button"
                      disabled={busy || !isRecording}
                      onClick={() => onCut(task)}
                      title="手動分段"
                      aria-label={`手動分段 ${user.name}`}
                      className="flex h-7 w-7 items-center justify-center rounded transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-35"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      <Scissors aria-hidden="true" className="h-4 w-4" />
                    </button>

                    <button
                      type="button"
                      onClick={() => onViewLogs(room.room_id)}
                      title="查看該房日誌"
                      aria-label={`查看 ${user.name} 日誌`}
                      className="flex h-7 w-7 items-center justify-center rounded transition-colors hover:bg-[var(--bg-hover)]"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      <ScrollText aria-hidden="true" className="h-4 w-4" />
                    </button>

                    <TaskCardMenu
                      task={task}
                      busy={busy}
                      onToggleMonitor={onToggleMonitor}
                      onRefreshRoomInfo={onRefreshRoomInfo}
                      onOpenSettings={onOpenSettings}
                      onRemoveImmediate={onRemoveImmediate}
                    />
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
        </table>
      </div>
    </div>
  );
}
