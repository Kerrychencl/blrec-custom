import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  ArrowLeft,
  Ban,
  ExternalLink,
  History,
  Play,
  RefreshCw,
  RotateCcw,
  Scissors,
  ScrollText,
  Settings2,
  Square,
  Video,
  VideoOff,
} from 'lucide-react';
import { api, ApiError } from '../api/client';
import { BiliImage } from '../components/BiliImage';
import { isTaskPostprocessing, PostprocessProgress } from '../components/PostprocessProgress';
import { SkipLiveConfirmModal } from '../components/SkipLiveConfirmModal';
import { RecordedFilesSection } from '../components/task-detail/RecordedFilesSection';
import { EffectiveParamCard, StreamInfoCard } from '../components/task-detail/StreamInfoCard';
import { TaskSettingsModal } from '../components/TaskSettingsModal';
import { useLiveMonitor } from '../context/LiveMonitorContext';
import { useToast } from '../context/ToastContext';
import {
  formatBytes,
  formatDuration,
  formatLiveStatus,
  formatQualityLabel,
  formatRate,
  formatRunningStatus,
  formatStreamFormat,
  formatTimestamp,
} from '../lib/format';
import type {
  DanmakuFileDetail,
  LogEntry,
  RoomCustomOptionsResponse,
  StreamProfile,
  TaskData,
  TaskParam,
  VideoFileDetail,
} from '../types/api';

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
  const [roomOptions, setRoomOptions] = useState<RoomCustomOptionsResponse | null>(null);
  const [skipConfirmOpen, setSkipConfirmOpen] = useState(false);
  const [skipSubmitting, setSkipSubmitting] = useState(false);

  const reqSeqRef = useRef(0);
  const inFlightRef = useRef(false);

  const task = useMemo(
    () => tasks.find((t) => t.room_info.room_id === roomId) ?? fallbackTask,
    [tasks, fallbackTask, roomId]
  );

  const loadDetails = useCallback(
    async (fromPoll = false) => {
      if (!Number.isFinite(roomId) || roomId <= 0) {
        reqSeqRef.current += 1;
        setNotFound(true);
        return;
      }
      if (fromPoll && inFlightRef.current) {
        return;
      }
      const seq = ++reqSeqRef.current;
      inFlightRef.current = true;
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
        if (seq !== reqSeqRef.current) return;
        setFallbackTask(td);
        setParam(p);
        setMetadata(m);
        setProfile(prof);
        setVideos(vids);
        setDanmakus(dms);
        setRecentLogs(logs.entries.slice(-10));
        setNotFound(false);
      } catch (err) {
        if (seq !== reqSeqRef.current) return;
        if (err instanceof ApiError && err.status === 404) {
          setNotFound(true);
        } else if (!fromPoll) {
          notify(err instanceof Error ? err.message : '載入房間詳細資料失敗', 'error');
        }
      } finally {
        if (seq === reqSeqRef.current) {
          inFlightRef.current = false;
        }
      }
    },
    [roomId, notify]
  );

  const loadRoomOptions = useCallback(async () => {
    if (!Number.isFinite(roomId) || roomId <= 0) return;
    try {
      const opts = await api.getRoomCustomOptions(roomId);
      setRoomOptions(opts);
    } catch {
      // ignore if room not found; loadDetails handles notFound
    }
  }, [roomId]);

  useEffect(() => {
    reqSeqRef.current += 1;
    inFlightRef.current = false;
    setFallbackTask(null);
    setNotFound(false);
  }, [roomId]);

  useEffect(() => {
    void loadRoomOptions();
  }, [loadRoomOptions]);

  useEffect(() => {
    void loadDetails(false);
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void loadDetails(true);
      }
    }, 4000);
    return () => window.clearInterval(timer);
  }, [loadDetails]);

  const closeSettingsModal = useCallback(() => setSettingsOpen(false), []);
  const handleSettingsSaved = useCallback(() => {
    void loadDetails();
    void loadRoomOptions();
  }, [loadDetails, loadRoomOptions]);

  const handleConfirmSkipLive = async (
    deleteFiles: boolean,
    autoResumeOnTitleChange: boolean
  ) => {
    setSkipSubmitting(true);
    try {
      const res = await api.skipCurrentLive(
        roomId,
        deleteFiles,
        autoResumeOnTitleChange
      );
      const deletedCount = res.data?.deleted_files?.length ?? 0;
      const failedCount = res.data?.failed_deletes?.length ?? 0;
      if (!deleteFiles) {
        notify('已停止本場後續錄製並保留已錄檔案（將自動轉檔且背景續收彈幕）', 'success');
      } else if (failedCount > 0) {
        notify(
          `已跳過本場錄製（已清理 ${deletedCount} 個檔案，另有 ${failedCount} 個檔案刪除失敗）`,
          'warning'
        );
      } else if (deletedCount > 0) {
        notify(`已跳過本場錄製並清理 ${deletedCount} 個半成品檔案`, 'success');
      } else {
        notify('已設定本場不錄，下次開播或重新推流時將自動恢復', 'success');
      }
      setSkipConfirmOpen(false);
      await Promise.all([refreshTasks(), loadDetails()]);
    } catch (err) {
      notify(err instanceof Error ? err.message : '設定本場不錄失敗', 'error');
    } finally {
      setSkipSubmitting(false);
    }
  };

  const handleResumeSkippedLive = async () => {
    setBusy(true);
    try {
      const res = await api.cancelSkipCurrentLive(roomId);
      notify(
        res.data?.resumed_recording
          ? '已取消本場跳過並恢復錄製'
          : '已取消本場跳過狀態',
        'success'
      );
      await Promise.all([refreshTasks(), loadDetails()]);
    } catch (err) {
      notify(err instanceof Error ? err.message : '恢復錄製失敗', 'error');
    } finally {
      setBusy(false);
    }
  };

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
  const isLive = room.live_status === 1;
  const isStopped = st.running_status === 'stopped' || !st.monitor_enabled;
  const isSkipping = Boolean(st.skipping_current_live) && !isStopped && st.recorder_enabled;
  const isTitleFiltered = Boolean(st.title_filtered) && !isSkipping && !isStopped && st.recorder_enabled;
  const canSkipLive = !isSkipping && !isStopped && st.recorder_enabled && (isLive || isRecording);
  const customOutDir = roomOptions?.overrides.out_dir ?? null;
  const customRemux = roomOptions?.overrides.remux_to_mp4 ?? null;

  return (
    <div className="space-y-4">
      {/* Breadcrumb & Quick Actions */}
      <div className="flex flex-col gap-2.5 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between sm:gap-2">
        <Link
          to="/tasks"
          className="inline-flex items-center gap-1.5 text-sm font-medium no-underline hover:underline"
          style={{ color: 'var(--text-secondary)' }}
        >
          <ArrowLeft aria-hidden="true" className="h-4 w-4" />
          返回盯台總覽
        </Link>

        <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              runAction(
                () => (st.monitor_enabled ? api.stopTask(roomId) : api.startTask(roomId)).then(() => {}),
                st.monitor_enabled ? '已停止監控' : '已啟動監控'
              )
            }
            className="flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:h-8 sm:min-h-0"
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
            className="flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:h-8 sm:min-h-0"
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
            className="flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-40 sm:h-8 sm:min-h-0"
            style={{ borderColor: 'var(--border-strong)', color: 'var(--accent)' }}
          >
            <Scissors aria-hidden="true" className="h-3.5 w-3.5" />
            手動分段
          </button>

          {isSkipping ? (
            <>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleResumeSkippedLive()}
                title="本場已跳過，下次開播／重推流自動恢復（點擊立即恢復錄製）"
                className="flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg border px-3 text-xs font-semibold transition-colors hover:brightness-110 disabled:opacity-50 sm:h-8 sm:min-h-0"
                style={{
                  background: 'var(--warn-soft)',
                  borderColor: 'var(--warn)',
                  color: 'var(--warn)',
                }}
              >
                <RotateCcw aria-hidden="true" className="h-3.5 w-3.5" />
                恢復錄製
              </button>
              <span
                className="col-span-2 inline-flex items-center justify-center rounded px-2 py-1 text-[11px] font-medium sm:col-span-1 sm:py-0.5"
                style={{ background: 'var(--warn-soft)', color: 'var(--warn)' }}
              >
                下次開播／重推流自動恢復
              </span>
            </>
          ) : (
            <>
              {canSkipLive && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setSkipConfirmOpen(true)}
                  className="flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg border px-3 text-xs font-semibold transition-colors hover:bg-[var(--danger-soft)] disabled:opacity-50 sm:h-8 sm:min-h-0"
                  style={{ borderColor: 'var(--danger)', color: 'var(--danger)' }}
                >
                  <Ban aria-hidden="true" className="h-3.5 w-3.5" />
                  本場不錄
                </button>
              )}
              {isTitleFiltered && (
                <span
                  className="col-span-2 inline-flex items-center justify-center rounded px-2 py-1 text-[11px] font-medium sm:col-span-1 sm:py-0.5"
                  style={{ background: 'var(--warn-soft)', color: 'var(--warn)' }}
                  title={st.matched_title_filter ?? undefined}
                >
                  因標題規則跳過・改標題後自動開始
                </span>
              )}
            </>
          )}

          <button
            type="button"
            disabled={busy}
            onClick={() =>
              runAction(() => api.updateTaskInfo(roomId).then(() => {}), '已更新房間資訊')
            }
            className="flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:h-8 sm:min-h-0"
            style={{ borderColor: 'var(--border-strong)' }}
          >
            <RefreshCw aria-hidden="true" className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} />
            更新資訊
          </button>

          <button
            type="button"
            onClick={() => setSettingsOpen(true)}
            className="flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] sm:h-8 sm:min-h-0"
            style={{ borderColor: 'var(--border-strong)' }}
          >
            <Settings2 aria-hidden="true" className="h-3.5 w-3.5" />
            單房設定
          </button>

          <button
            type="button"
            onClick={() => navigate(`/history/streamer/${roomId}`)}
            className="flex min-h-[40px] cursor-pointer items-center justify-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] sm:h-8 sm:min-h-0"
            style={{ borderColor: 'var(--border-strong)' }}
          >
            <History aria-hidden="true" className="h-3.5 w-3.5" />
            錄製歷史
          </button>

          <button
            type="button"
            onClick={() => navigate(`/logs?q=${roomId}`)}
            className="col-span-2 flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg px-3 text-xs font-semibold text-white sm:col-span-1 sm:h-8 sm:min-h-0"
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
            {isSkipping && (
              <span
                className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold"
                style={{ background: 'var(--warn-soft)', color: 'var(--warn)' }}
                title="下次開播或重新推流時會自動恢復錄製"
              >
                本場已跳過（下次開播／重推流自動恢復）
              </span>
            )}
            {isTitleFiltered && (
              <span
                className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold"
                style={{ background: 'var(--warn-soft)', color: 'var(--warn)' }}
                title={st.matched_title_filter ?? undefined}
              >
                標題已跳過
              </span>
            )}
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

          {isTitleFiltered && (
            <div
              className="rounded-md px-2.5 py-1.5 text-xs"
              style={{ background: 'var(--warn-soft)', color: 'var(--warn)' }}
              title={st.matched_title_filter ?? undefined}
            >
              因標題規則跳過錄製（改標題後自動開始）
              {st.matched_title_filter ? `・命中規則：${st.matched_title_filter}` : ''}
            </div>
          )}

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

          {(customOutDir || customRemux !== null) && (
            <div
              className="flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-md border px-2.5 py-1.5 text-xs"
              style={{
                background: 'var(--bg-canvas)',
                borderColor: 'var(--border-subtle)',
                color: 'var(--text-secondary)',
              }}
            >
              {customOutDir && (
                <span className="min-w-0 break-all">
                  自訂存檔目錄：
                  <strong className="font-mono-num" style={{ color: 'var(--text-primary)' }}>
                    {customOutDir}
                  </strong>
                </span>
              )}
              {customRemux === false && (
                <span
                  className="shrink-0 rounded px-1.5 py-0.5 text-[11px] font-semibold"
                  style={{ background: 'var(--warn-soft)', color: 'var(--warn)' }}
                >
                  已關閉自動轉 MP4
                </span>
              )}
              {customRemux === true && roomOptions?.global_defaults.remux_to_mp4 === false && (
                <span
                  className="shrink-0 rounded px-1.5 py-0.5 text-[11px] font-semibold"
                  style={{ background: 'var(--ok-soft)', color: 'var(--ok)' }}
                >
                  單房強制啟用自動轉 MP4
                </span>
              )}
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
      <section aria-label="即時錄製數據" className="grid grid-cols-2 gap-2.5 sm:gap-3 lg:grid-cols-4 xl:grid-cols-6">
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
            value: `${formatStreamFormat(st.real_stream_format)}・${formatQualityLabel(st.real_quality_number, st.is_transcoded)}`,
            sub: st.is_transcoded
              ? 'Bilibili 二壓轉碼串流'
              : `監控 ${st.monitor_enabled ? '啟用' : '停用'} / 錄製 ${st.recorder_enabled ? '啟用' : '停用'}`,
            warn: Boolean(st.is_transcoded),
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
            className={`rounded-xl border p-3.5 ${card.monoSmall ? 'col-span-2 sm:col-span-1' : ''}`}
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
              {card.label}
            </div>
            <div
              className={`font-mono-num mt-1 font-bold ${card.monoSmall ? 'break-all sm:truncate' : 'truncate'} ${
                card.monoSmall ? 'text-xs' : 'text-base'
              }`}
              style={{
                color: card.warn
                  ? 'var(--warn)'
                  : card.accent
                    ? 'var(--accent)'
                    : 'var(--text-primary)',
              }}
              title={card.value}
            >
              {card.value}
            </div>
            <div
              className="mt-1 truncate text-xs"
              style={{ color: card.warn ? 'var(--warn)' : 'var(--text-muted)' }}
            >
              {card.sub}
            </div>
          </div>
        ))}
      </section>

      {/* Section Tabs */}
      <div
        role="tablist"
        aria-label="房間詳細分頁"
        className="no-scrollbar flex flex-nowrap gap-1 overflow-x-auto border-b sm:flex-wrap sm:overflow-visible"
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
              className="min-h-[42px] shrink-0 whitespace-nowrap border-b-2 px-4 py-2 text-sm font-medium transition-colors sm:min-h-0"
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

      {activeTab === 'files' && <RecordedFilesSection videos={videos} danmakus={danmakus} />}
      {activeTab === 'stream' && (
        <StreamInfoCard
          profile={profile}
          metadata={metadata}
          streamFormat={st.real_stream_format}
          qualityNumber={st.real_quality_number}
          isTranscoded={st.is_transcoded}
        />
      )}
      {activeTab === 'param' && param && (
        <EffectiveParamCard param={param} onEditOverrides={() => setSettingsOpen(true)} />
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
              <div key={`${entry.ts}-${i}`} className="flex flex-wrap gap-x-2 gap-y-0.5 break-all sm:flex-nowrap">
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

      <SkipLiveConfirmModal
        task={skipConfirmOpen ? task : null}
        submitting={skipSubmitting}
        onClose={() => setSkipConfirmOpen(false)}
        onConfirm={(_task, deleteFiles, autoResumeOnTitleChange) =>
          void handleConfirmSkipLive(deleteFiles, autoResumeOnTitleChange)
        }
      />
    </div>
  );
}
