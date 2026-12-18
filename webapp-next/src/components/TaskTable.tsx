import { Link } from 'react-router-dom';
import { Scissors, ScrollText } from 'lucide-react';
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
  onOpenSettings,
  onViewLogs,
  onRemoveImmediate,
}: TaskTableProps) {
  return (
    <div
      tabIndex={0}
      role="region"
      aria-label="房間監控精簡清單"
      className="table-wrapper scroller"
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
                        color: isRecording
                          ? 'var(--live)'
                          : isPost
                            ? 'var(--warn)'
                            : isStopped
                              ? 'var(--text-muted)'
                              : isLive
                                ? 'var(--live)'
                                : 'var(--ok)',
                      }}
                    >
                      <span
                        className="h-2 w-2 rounded-full"
                        style={{ background: 'currentColor' }}
                      />
                      {isStopped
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
  );
}
