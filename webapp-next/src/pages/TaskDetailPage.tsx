import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  ArrowLeft,
  ExternalLink,
  FileVideo,
  History,
  MessageSquareText,
  Play,
  RefreshCw,
  Scissors,
  ScrollText,
  Settings2,
  Square,
  Video,
  VideoOff,
} from 'lucide-react';
import { api } from '../api/client';
import { BiliImage } from '../components/BiliImage';
import { isTaskPostprocessing, PostprocessProgress } from '../components/PostprocessProgress';
import { TaskSettingsModal } from '../components/TaskSettingsModal';
import { useLiveMonitor } from '../context/LiveMonitorContext';
import { useToast } from '../context/ToastContext';
import {
  basename,
  formatBytes,
  formatDuration,
  formatFileStatus,
  formatLiveStatus,
  formatQuality,
  formatRate,
  formatRunningStatus,
  formatStreamFormat,
  formatTimestamp,
} from '../lib/format';
import type {
  DanmakuFileDetail,
  LogEntry,
  StreamProfile,
  TaskData,
  TaskParam,
  VideoFileDetail,
} from '../types/api';

function formatFps(raw?: string): string {
  if (!raw) return '—';
  const parts = raw.split('/');
  if (parts.length === 2) {
    const num = Number(parts[0]);
    const den = Number(parts[1]);
    if (den > 0 && Number.isFinite(num / den)) {
      return `${(num / den).toFixed(2)} fps`;
    }
  }
  return raw;
}

export function TaskDetailPage() {
  const { roomId: roomIdParam } = useParams();
  const roomId = Number(roomIdParam);
  const navigate = useNavigate();
  const { tasks, refreshTasks } = useLiveMonitor();
  const { notify } = useToast();

  const [fallbackTask, setFallbackTask] = useState<TaskData | null>(null);
  const [param, setParam] = useState<TaskParam | null>(null);
  const [metadata, setMetadata] = useState<Record<string, unknown>>({});
  const [profile, setProfile] = useState<StreamProfile>({});
  const [videos, setVideos] = useState<VideoFileDetail[]>([]);
  const [danmakus, setDanmakus] = useState<DanmakuFileDetail[]>([]);
  const [recentLogs, setRecentLogs] = useState<LogEntry[]>([]);
  const [activeTab, setActiveTab] = useState<'files' | 'stream' | 'param'>('files');
  const [busy, setBusy] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [notFound, setNotFound] = useState(false);

  const task = useMemo(
    () => tasks.find((t) => t.room_info.room_id === roomId) ?? fallbackTask,
    [tasks, fallbackTask, roomId]
  );

  const loadDetails = useCallback(async () => {
    if (!Number.isFinite(roomId) || roomId <= 0) {
      setNotFound(true);
      return;
    }
    try {
      const [td, p, m, prof, vids, dms, logs] = await Promise.all([
        api.getTaskData(roomId),
        api.getTaskParam(roomId),
        api.getTaskMetadata(roomId),
        api.getTaskProfile(roomId),
        api.getTaskVideos(roomId),
        api.getTaskDanmakus(roomId),
        api.getLogTail({ q: String(roomId), lines: 20 }).catch(() => ({ entries: [] as LogEntry[] })),
      ]);
      setFallbackTask(td);
      setParam(p);
      setMetadata(m);
      setProfile(prof);
      setVideos(vids);
      setDanmakus(dms);
      setRecentLogs(logs.entries.slice(-10));
      setNotFound(false);
    } catch {
      setNotFound(true);
    }
  }, [roomId]);

  useEffect(() => {
    void loadDetails();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void loadDetails();
      }
    }, 4000);
    return () => window.clearInterval(timer);
  }, [loadDetails]);

  const closeSettingsModal = useCallback(() => setSettingsOpen(false), []);
  const handleSettingsSaved = useCallback(() => {
    void loadDetails();
  }, [loadDetails]);

  const runAction = async (fn: () => Promise<void>, successMsg: string) => {
    setBusy(true);
    try {
      await fn();
      notify(successMsg, 'success');
      await Promise.all([refreshTasks(), loadDetails()]);
    } catch (err) {
      notify(err instanceof Error ? err.message : '操作失敗', 'error');
    } finally {
      setBusy(false);
    }
  };

  if (notFound) {
    return (
      <div
        className="rounded-xl border p-8 text-center"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>
          找不到房間 #{roomIdParam} 的任務資料。
        </p>
        <Link
          to="/tasks"
          className="mt-4 inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-sm font-semibold text-white no-underline"
          style={{ background: 'var(--accent-strong)' }}
        >
          <ArrowLeft aria-hidden="true" className="h-4 w-4" />
          返回盯台總覽
        </Link>
      </div>
    );
  }

  if (!task) {
    return (
      <div
        className="rounded-xl border py-16 text-center text-sm"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
      >
        正在載入房間詳細資料...
      </div>
    );
  }

  const { user_info: user, room_info: room, task_status: st } = task;
  const isRecording = st.running_status === 'recording';
  const isPost = isTaskPostprocessing(st);

  const videoStream = profile.streams?.find((s) => s.codec_type === 'video');
  const audioStream = profile.streams?.find((s) => s.codec_type === 'audio');
  const metadataEntries = Object.entries(metadata).filter(([k]) => k !== 'keyframes');

  return (
    <div className="space-y-4">
      {/* Breadcrumb & Quick Actions */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link
          to="/tasks"
          className="inline-flex items-center gap-1.5 text-sm font-medium no-underline hover:underline"
          style={{ color: 'var(--text-secondary)' }}
        >
          <ArrowLeft aria-hidden="true" className="h-4 w-4" />
          返回盯台總覽
        </Link>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              runAction(
                () => (st.monitor_enabled ? api.stopTask(roomId) : api.startTask(roomId)).then(() => {}),
                st.monitor_enabled ? '已停止監控' : '已啟動監控'
              )
            }
            className="flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
            style={{ borderColor: 'var(--border-strong)' }}
          >
            {st.monitor_enabled ? (
              <>
                <Square aria-hidden="true" className="h-3.5 w-3.5" />
                停止監控
              </>
            ) : (
              <>
                <Play aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--ok)' }} />
                啟動監控
              </>
            )}
          </button>

          <button
            type="button"
            disabled={busy}
            onClick={() =>
              runAction(
                () =>
                  (st.recorder_enabled
                    ? api.disableRecorder(roomId)
                    : api.enableRecorder(roomId)
                  ).then(() => {}),
                st.recorder_enabled ? '已關閉自動錄製' : '已開啟自動錄製'
              )
            }
            className="flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
            style={{
              borderColor: 'var(--border-strong)',
              color: st.recorder_enabled ? 'var(--live)' : 'var(--ok)',
            }}
          >
            {st.recorder_enabled ? (
              <>
                <VideoOff aria-hidden="true" className="h-3.5 w-3.5" />
                關閉錄製
              </>
            ) : (
              <>
                <Video aria-hidden="true" className="h-3.5 w-3.5" />
                開啟錄製
              </>
            )}
          </button>

          <button
            type="button"
            disabled={busy || !isRecording}
            onClick={() =>
              runAction(() => api.cutStream(roomId).then(() => {}), '已觸發手動分段')
            }
            className="flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-40"
            style={{ borderColor: 'var(--border-strong)', color: 'var(--accent)' }}
          >
            <Scissors aria-hidden="true" className="h-3.5 w-3.5" />
            手動分段
          </button>

          <button
            type="button"
            disabled={busy}
            onClick={() =>
              runAction(() => api.updateTaskInfo(roomId).then(() => {}), '已更新房間資訊')
            }
            className="flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
            style={{ borderColor: 'var(--border-strong)' }}
          >
            <RefreshCw aria-hidden="true" className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} />
            更新資訊
          </button>

          <button
            type="button"
            onClick={() => setSettingsOpen(true)}
            className="flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
            style={{ borderColor: 'var(--border-strong)' }}
          >
            <Settings2 aria-hidden="true" className="h-3.5 w-3.5" />
            單房設定
          </button>

          <button
            type="button"
            onClick={() => navigate(`/history?room=${roomId}`)}
            className="flex h-8 cursor-pointer items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
            style={{ borderColor: 'var(--border-strong)' }}
          >
            <History aria-hidden="true" className="h-3.5 w-3.5" />
            錄製歷史
          </button>

          <button
            type="button"
            onClick={() => navigate(`/logs?q=${roomId}`)}
            className="flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-semibold text-white"
            style={{ background: 'var(--accent-strong)' }}
          >
            <ScrollText aria-hidden="true" className="h-3.5 w-3.5" />
            該房即時日誌
          </button>
        </div>
      </div>

      {/* Room Overview Header Card */}
      <section
        className="flex flex-col gap-4 rounded-xl border p-4 sm:flex-row"
        style={{
          background: 'var(--bg-surface)',
          borderColor: isRecording ? 'var(--live)' : 'var(--border-subtle)',
        }}
      >
        <div
          className="aspect-video w-full shrink-0 overflow-hidden rounded-lg sm:w-56"
          style={{ background: 'var(--bg-subtle)' }}
        >
          <BiliImage
            src={room.cover}
            alt={`${user.name} 直播間封面`}
            kind="cover"
            className="h-full w-full object-cover"
          />
        </div>

        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <BiliImage
              src={user.face}
              alt={`${user.name} 頭像`}
              kind="avatar"
              className="h-8 w-8 rounded-full object-cover"
            />
            <h1 className="text-lg font-bold tracking-tight">{user.name}</h1>
            <span
              className="rounded-full px-2.5 py-0.5 text-xs font-semibold"
              style={{
                background: isRecording
                  ? 'var(--live-soft)'
                  : isPost
                    ? 'var(--warn-soft)'
                    : 'var(--bg-subtle)',
                color: isRecording
                  ? 'var(--live)'
                  : isPost
                    ? 'var(--warn)'
                    : 'var(--text-secondary)',
              }}
            >
              {formatRunningStatus(st.running_status)}
            </span>
            <span
              className="rounded-full px-2 py-0.5 text-xs"
              style={{ background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }}
            >
              {formatLiveStatus(room.live_status)}
            </span>
            <a
              href={`https://live.bilibili.com/${room.room_id}`}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 text-xs no-underline hover:underline"
              style={{ color: 'var(--accent)' }}
            >
              前往直播間
              <ExternalLink aria-hidden="true" className="h-3 w-3" />
            </a>
          </div>

          <p className="text-sm font-medium">{room.title || '（無標題）'}</p>

          <div
            className="flex flex-wrap gap-x-4 gap-y-1 text-xs"
            style={{ color: 'var(--text-muted)' }}
          >
            <span>
              房間號：<strong className="font-mono-num" style={{ color: 'var(--text-secondary)' }}>{room.room_id}</strong>
              {room.short_room_id > 0 && `（短號 ${room.short_room_id}）`}
            </span>
            <span>
              UID：<strong className="font-mono-num" style={{ color: 'var(--text-secondary)' }}>{user.uid}</strong>
            </span>
            <span>
              分區：{room.parent_area_name} / {room.area_name}
            </span>
            {room.live_start_time > 0 && (
              <span>開播時間：{formatTimestamp(room.live_start_time)}</span>
            )}
          </div>

          {st.recording_path && (
            <div
              className="font-mono-num rounded-md px-2.5 py-1.5 text-xs break-all"
              style={{ background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }}
            >
              寫入路徑：{st.recording_path}
            </div>
          )}

          {isPost && (
            <div className="pt-1">
              <PostprocessProgress status={st} />
            </div>
          )}
        </div>
      </section>

      {/* Live Numeric Telemetry Cards (replaces heavy ECharts) */}
      <section aria-label="即時錄製數據" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-6">
        {[
          { label: '錄製時長', value: formatDuration(st.rec_elapsed), sub: '目前分段累積' },
          {
            label: '寫入速度',
            value: formatRate(st.rec_rate),
            sub: `下載 ${formatRate(st.dl_rate)}`,
            accent: isRecording,
          },
          {
            label: '已錄大小',
            value: formatBytes(st.rec_total),
            sub: `已下載 ${formatBytes(st.dl_total)}`,
          },
          {
            label: '彈幕累計',
            value: st.danmu_total.toLocaleString(),
            sub: `${st.danmu_rate.toFixed(1)} 條 / 分`,
          },
          {
            label: '實測格式 / 畫質',
            value: `${formatStreamFormat(st.real_stream_format)}・${formatQuality(st.real_quality_number)}`,
            sub: `監控 ${st.monitor_enabled ? '啟用' : '停用'} / 錄製 ${st.recorder_enabled ? '啟用' : '停用'}`,
          },
          {
            label: '串流線路主機',
            value: st.stream_host || '—',
            sub: st.stream_url ? '已連線至串流節點' : '目前無串流連線',
            monoSmall: true,
          },
        ].map((card) => (
          <div
            key={card.label}
            className="rounded-xl border p-3.5"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
              {card.label}
            </div>
            <div
              className={`font-mono-num mt-1 truncate font-bold ${
                card.monoSmall ? 'text-xs' : 'text-base'
              }`}
              style={{ color: card.accent ? 'var(--accent)' : 'var(--text-primary)' }}
              title={card.value}
            >
              {card.value}
            </div>
            <div className="mt-1 truncate text-xs" style={{ color: 'var(--text-muted)' }}>
              {card.sub}
            </div>
          </div>
        ))}
      </section>

      {/* Section Tabs */}
      <div
        role="tablist"
        aria-label="房間詳細分頁"
        className="flex flex-wrap gap-1 border-b"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        {(
          [
            ['files', `影片與彈幕檔案 (${videos.length + danmakus.length})`],
            ['stream', '串流技術規格與中繼資料'],
            ['param', '生效錄製參數'],
          ] as const
        ).map(([key, label]) => {
          const active = activeTab === key;
          return (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setActiveTab(key)}
              className="border-b-2 px-4 py-2 text-sm font-medium transition-colors"
              style={{
                borderColor: active ? 'var(--accent)' : 'transparent',
                color: active ? 'var(--accent)' : 'var(--text-secondary)',
              }}
            >
              {label}
            </button>
          );
        })}
      </div>

      {/* Tab 1: Videos & Danmakus */}
      {activeTab === 'files' && (
        <div className="grid gap-4 lg:grid-cols-2">
          <section className="space-y-2">
            <h2 className="flex items-center gap-1.5 text-sm font-semibold">
              <FileVideo aria-hidden="true" className="h-4 w-4" style={{ color: 'var(--accent)' }} />
              已錄製影片清單 ({videos.length})
            </h2>
            <div tabIndex={0} role="region" aria-label="已錄製影片清單" className="table-wrapper scroller max-h-96">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">檔名</th>
                    <th scope="col">大小</th>
                    <th scope="col">狀態</th>
                  </tr>
                </thead>
                <tbody>
                  {videos.length === 0 ? (
                    <tr>
                      <td colSpan={3} className="py-6 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
                        目前尚無本次工作階段的影片紀錄
                      </td>
                    </tr>
                  ) : (
                    videos.map((v) => (
                      <tr key={v.path}>
                        <td className="font-mono-num max-w-[22rem] truncate text-xs" title={v.path}>
                          {basename(v.path)}
                        </td>
                        <td className="font-mono-num whitespace-nowrap text-xs">
                          {formatBytes(v.size)}
                        </td>
                        <td className="whitespace-nowrap text-xs">
                          <span
                            className="rounded-full px-2 py-0.5 text-xs font-medium"
                            style={{
                              background:
                                v.status === 'completed'
                                  ? 'var(--ok-soft)'
                                  : v.status === 'recording'
                                    ? 'var(--live-soft)'
                                    : 'var(--warn-soft)',
                              color:
                                v.status === 'completed'
                                  ? 'var(--ok)'
                                  : v.status === 'recording'
                                    ? 'var(--live)'
                                    : 'var(--warn)',
                            }}
                          >
                            {formatFileStatus(v.status)}
                          </span>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>

          <section className="space-y-2">
            <h2 className="flex items-center gap-1.5 text-sm font-semibold">
              <MessageSquareText aria-hidden="true" className="h-4 w-4" style={{ color: 'var(--accent)' }} />
              已錄製彈幕檔清單 ({danmakus.length})
            </h2>
            <div tabIndex={0} role="region" aria-label="已錄製彈幕檔清單" className="table-wrapper scroller max-h-96">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">檔名</th>
                    <th scope="col">大小</th>
                    <th scope="col">狀態</th>
                  </tr>
                </thead>
                <tbody>
                  {danmakus.length === 0 ? (
                    <tr>
                      <td colSpan={3} className="py-6 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
                        目前尚無本次工作階段的彈幕檔紀錄
                      </td>
                    </tr>
                  ) : (
                    danmakus.map((d) => (
                      <tr key={d.path}>
                        <td className="font-mono-num max-w-[22rem] truncate text-xs" title={d.path}>
                          {basename(d.path)}
                        </td>
                        <td className="font-mono-num whitespace-nowrap text-xs">
                          {formatBytes(d.size)}
                        </td>
                        <td className="whitespace-nowrap text-xs">
                          <span
                            className="rounded-full px-2 py-0.5 text-xs font-medium"
                            style={{
                              background: d.status === 'completed' ? 'var(--ok-soft)' : 'var(--live-soft)',
                              color: d.status === 'completed' ? 'var(--ok)' : 'var(--live)',
                            }}
                          >
                            {formatFileStatus(d.status)}
                          </span>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}

      {/* Tab 2: Stream Profile & Metadata */}
      {activeTab === 'stream' && (
        <div className="grid gap-4 lg:grid-cols-2">
          <section
            className="space-y-3 rounded-xl border p-4"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <h2 className="text-sm font-semibold">串流分析規格 (Stream Profile)</h2>
            {!videoStream && !audioStream && !profile.format ? (
              <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                目前尚無串流分析資料（須在開始錄製並取得串流標頭後顯示）。
              </p>
            ) : (
              <div className="space-y-3 text-xs">
                {videoStream && (
                  <div className="rounded-lg p-3" style={{ background: 'var(--bg-subtle)' }}>
                    <div className="mb-1.5 font-semibold" style={{ color: 'var(--accent)' }}>
                      視訊軌
                    </div>
                    <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5">
                      <div>
                        <dt style={{ color: 'var(--text-muted)' }}>編碼</dt>
                        <dd className="font-mono-num m-0 font-medium">
                          {videoStream.codec_name || '—'} {videoStream.profile ? `(${videoStream.profile})` : ''}
                        </dd>
                      </div>
                      <div>
                        <dt style={{ color: 'var(--text-muted)' }}>解析度</dt>
                        <dd className="font-mono-num m-0 font-medium">
                          {videoStream.width && videoStream.height
                            ? `${videoStream.width} × ${videoStream.height}`
                            : '—'}
                        </dd>
                      </div>
                      <div>
                        <dt style={{ color: 'var(--text-muted)' }}>影格率</dt>
                        <dd className="font-mono-num m-0 font-medium">
                          {formatFps(videoStream.avg_frame_rate || videoStream.r_frame_rate)}
                        </dd>
                      </div>
                      <div>
                        <dt style={{ color: 'var(--text-muted)' }}>像素格式</dt>
                        <dd className="font-mono-num m-0 font-medium">{videoStream.pix_fmt || '—'}</dd>
                      </div>
                    </dl>
                  </div>
                )}

                {audioStream && (
                  <div className="rounded-lg p-3" style={{ background: 'var(--bg-subtle)' }}>
                    <div className="mb-1.5 font-semibold" style={{ color: 'var(--ok)' }}>
                      音訊軌
                    </div>
                    <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5">
                      <div>
                        <dt style={{ color: 'var(--text-muted)' }}>編碼</dt>
                        <dd className="font-mono-num m-0 font-medium">
                          {audioStream.codec_name || '—'} {audioStream.profile ? `(${audioStream.profile})` : ''}
                        </dd>
                      </div>
                      <div>
                        <dt style={{ color: 'var(--text-muted)' }}>取樣率 / 聲道</dt>
                        <dd className="font-mono-num m-0 font-medium">
                          {audioStream.sample_rate ? `${audioStream.sample_rate} Hz` : '—'}
                          {audioStream.channel_layout ? ` / ${audioStream.channel_layout}` : ''}
                        </dd>
                      </div>
                    </dl>
                  </div>
                )}

                {profile.format && (
                  <details className="rounded-lg border p-2.5" style={{ borderColor: 'var(--border-subtle)' }}>
                    <summary className="cursor-pointer font-medium">
                      容器與節點標籤（{profile.format.format_name || 'format'}）
                    </summary>
                    <pre className="font-mono-num scroller mt-2 max-h-56 overflow-auto text-xs">
                      {JSON.stringify(profile.format, null, 2)}
                    </pre>
                  </details>
                )}
              </div>
            )}
          </section>

          <section
            className="space-y-3 rounded-xl border p-4"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <h2 className="text-sm font-semibold">串流中繼資料 (Metadata)</h2>
            {metadataEntries.length === 0 ? (
              <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                目前尚無串流中繼資料。
              </p>
            ) : (
              <dl className="grid grid-cols-2 gap-2 text-xs">
                {metadataEntries.map(([k, v]) => (
                  <div
                    key={k}
                    className="rounded-md px-2.5 py-1.5"
                    style={{ background: 'var(--bg-subtle)' }}
                  >
                    <dt className="truncate text-xs" style={{ color: 'var(--text-muted)' }}>
                      {k}
                    </dt>
                    <dd className="font-mono-num m-0 truncate font-medium" title={String(v)}>
                      {typeof v === 'object' ? JSON.stringify(v) : String(v)}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </section>
        </div>
      )}

      {/* Tab 3: Effective Parameters */}
      {activeTab === 'param' && param && (
        <section
          className="rounded-xl border p-4"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold">目前生效參數（已合併全域與單房覆寫）</h2>
            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              className="text-xs font-medium underline"
              style={{ color: 'var(--accent)' }}
            >
              編輯單房覆寫
            </button>
          </div>
          <dl className="grid gap-2.5 text-xs sm:grid-cols-2 lg:grid-cols-3">
            {[
              ['輸出目錄', param.out_dir],
              ['路徑範本', param.path_template],
              ['單檔大小上限', param.filesize_limit ? formatBytes(param.filesize_limit) : '不限'],
              ['單檔時長上限', param.duration_limit ? formatDuration(param.duration_limit) : '不限'],
              ['串流格式', formatStreamFormat(param.stream_format)],
              ['錄製模式', param.recording_mode === 'raw' ? '原始模式' : '標準模式'],
              ['目標畫質', formatQuality(param.quality_number)],
              ['fMP4 逾時 / 讀取逾時', `${param.fmp4_stream_timeout} 秒 / ${param.read_timeout} 秒`],
              ['斷線重連逾時', param.disconnection_timeout ? `${param.disconnection_timeout} 秒` : '—'],
              ['寫入緩衝', formatBytes(param.buffer_size, 0)],
              ['儲存封面', param.save_cover ? `啟用（${param.cover_save_strategy}）` : '停用'],
              ['轉封裝 MP4 / 中繼資料', `${param.remux_to_mp4 ? '啟用' : '停用'} / ${param.inject_extra_metadata ? '啟用' : '停用'}`],
              ['來源檔刪除策略', param.delete_source],
              ['彈幕記錄', `禮物:${param.record_gift_send ? '開' : '關'} / 上艦:${param.record_guard_buy ? '開' : '關'} / SC:${param.record_super_chat ? '開' : '關'}`],
              ['Cookie 狀態', param.cookie ? '已設定（已隱藏內容）' : '未設定'],
            ].map(([label, val]) => (
              <div
                key={label}
                className="rounded-lg px-3 py-2"
                style={{ background: 'var(--bg-subtle)' }}
              >
                <dt className="text-xs" style={{ color: 'var(--text-muted)' }}>
                  {label}
                </dt>
                <dd className="font-mono-num m-0 mt-0.5 break-all font-medium">{val}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      {/* Embedded Recent Room Logs */}
      <section
        className="rounded-xl border p-4"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <div className="mb-2.5 flex items-center justify-between">
          <h2 className="text-sm font-semibold">該房最近日誌預覽</h2>
          <Link
            to={`/logs?q=${roomId}`}
            className="text-xs font-medium no-underline hover:underline"
            style={{ color: 'var(--accent)' }}
          >
            開啟完整即時日誌 →
          </Link>
        </div>
        {recentLogs.length === 0 ? (
          <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
            目前日誌檔中尚無此房間號的紀錄。
          </p>
        ) : (
          <div
            className="font-mono-num scroller max-h-52 space-y-1 overflow-y-auto rounded-lg p-3 text-xs"
            style={{ background: 'var(--bg-canvas)' }}
          >
            {recentLogs.map((entry, i) => (
              <div key={`${entry.ts}-${i}`} className="flex gap-2 break-all">
                <span className="shrink-0 opacity-60">{entry.ts.slice(11, 19)}</span>
                <span
                  className="shrink-0 font-bold"
                  style={{
                    color:
                      entry.level === 'ERROR' || entry.level === 'CRITICAL'
                        ? 'var(--danger)'
                        : entry.level === 'WARNING'
                          ? 'var(--warn)'
                          : 'var(--accent)',
                  }}
                >
                  {entry.level}
                </span>
                <span>{entry.text}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      <TaskSettingsModal
        roomId={settingsOpen ? roomId : null}
        roomLabel={`${user.name} (#${roomId})`}
        onClose={closeSettingsModal}
        onSaved={handleSettingsSaved}
      />
    </div>
  );
}
