import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowUpDown,
  ChevronDown,
  ChevronUp,
  LayoutGrid,
  List,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Scale,
  Search,
  Square,
} from 'lucide-react';
import { api } from '../api/client';
import { AddTaskModal } from '../components/AddTaskModal';
import { isTaskPostprocessing } from '../components/PostprocessProgress';
import { SkipLiveConfirmModal } from '../components/SkipLiveConfirmModal';
import { TaskCard } from '../components/TaskCard';
import { TaskSettingsModal } from '../components/TaskSettingsModal';
import { TaskTable } from '../components/TaskTable';
import { useLiveMonitor } from '../context/LiveMonitorContext';
import { useToast } from '../context/ToastContext';
import { basename } from '../lib/format';
import type { PostprocessFailedItem, TaskData } from '../types/api';

type FilterTab = 'all' | 'living' | 'recording' | 'preparing' | 'stopped';
type ViewMode = 'cards' | 'list';

const VIEW_STORAGE_KEY = 'blrec-tasks-view';

function loadViewMode(): ViewMode {
  try {
    const saved = localStorage.getItem(VIEW_STORAGE_KEY);
    if (saved === 'list' || saved === 'cards') return saved;
  } catch {
    // ignore storage restriction
  }
  return 'cards';
}

function isActiveStatus(t: TaskData): boolean {
  return t.task_status.running_status === 'recording' || isTaskPostprocessing(t.task_status);
}

export function TasksPage() {
  const { tasks, loading, connected, postprocessingCount, refreshTasks } = useLiveMonitor();
  const { notify } = useToast();
  const navigate = useNavigate();

  const [viewMode, setViewMode] = useState<ViewMode>(() => loadViewMode());
  const [filter, setFilter] = useState<FilterTab>('all');
  const [query, setQuery] = useState('');
  const [reversed, setReversed] = useState(false);
  const [busyRoomIds, setBusyRoomIds] = useState<Set<number>>(() => new Set());
  const [addOpen, setAddOpen] = useState(false);
  const [settingsTarget, setSettingsTarget] = useState<{ roomId: number; label: string } | null>(null);
  const [skipConfirmTask, setSkipConfirmTask] = useState<TaskData | null>(null);
  const [skipSubmitting, setSkipSubmitting] = useState(false);
  const [failedItems, setFailedItems] = useState<PostprocessFailedItem[]>([]);
  const [failedExpanded, setFailedExpanded] = useState(false);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [retryingAll, setRetryingAll] = useState(false);

  const loadFailedPostprocess = useCallback(async () => {
    try {
      const items = await api.getFailedPostprocessTasks();
      setFailedItems(items);
    } catch {
      // ignore transient error
    }
  }, []);

  useEffect(() => {
    void loadFailedPostprocess();
  }, [loadFailedPostprocess, postprocessingCount]);

  const roomNameMap = useMemo(() => {
    const map = new Map<number, string>();
    for (const t of tasks) {
      map.set(t.room_info.room_id, t.user_info.name);
    }
    return map;
  }, [tasks]);

  const handleRetrySingleFailed = async (item: PostprocessFailedItem) => {
    setRetryingId(item.id);
    try {
      await api.retryPostprocessTask(item.id);
      notify(`已重新加入轉檔佇列：${basename(item.source_path)}`, 'success');
      await Promise.all([loadFailedPostprocess(), refreshTasks()]);
    } catch (err) {
      notify(err instanceof Error ? err.message : '重新轉檔失敗', 'error');
    } finally {
      setRetryingId(null);
    }
  };

  const handleRetryAllFailed = async () => {
    setRetryingAll(true);
    try {
      const res = await api.retryAllFailedPostprocessTasks();
      const requeuedCount = res.data?.requeued?.length ?? 0;
      const skippedCount = res.data?.skipped?.length ?? 0;
      if (skippedCount > 0) {
        notify(
          `已重新入列 ${requeuedCount} 筆轉檔任務，略過 ${skippedCount} 筆（請確認房間錄製器已啟用）`,
          requeuedCount > 0 ? 'warning' : 'error'
        );
      } else if (requeuedCount > 0) {
        notify(`已重新入列全部 ${requeuedCount} 筆轉檔失敗任務`, 'success');
      } else {
        notify('目前沒有可重新入列的轉檔失敗任務', 'info');
      }
      await Promise.all([loadFailedPostprocess(), refreshTasks()]);
    } catch (err) {
      notify(err instanceof Error ? err.message : '全部重試失敗', 'error');
    } finally {
      setRetryingAll(false);
    }
  };

  const closeSettingsModal = useCallback(() => setSettingsTarget(null), []);
  const handleSettingsSaved = useCallback(() => {
    void refreshTasks();
  }, [refreshTasks]);

  const changeViewMode = (mode: ViewMode) => {
    setViewMode(mode);
    try {
      localStorage.setItem(VIEW_STORAGE_KEY, mode);
    } catch {
      // ignore
    }
  };

  const withRoomBusy = async (roomId: number, fn: () => Promise<void>) => {
    setBusyRoomIds((prev) => new Set(prev).add(roomId));
    try {
      await fn();
      await refreshTasks();
    } catch (err) {
      notify(err instanceof Error ? err.message : '操作失敗', 'error');
    } finally {
      setBusyRoomIds((prev) => {
        const next = new Set(prev);
        next.delete(roomId);
        return next;
      });
    }
  };

  const handleToggleMonitor = (task: TaskData) => {
    const rid = task.room_info.room_id;
    const enabled = task.task_status.monitor_enabled;
    void withRoomBusy(rid, async () => {
      if (enabled) {
        await api.stopTask(rid);
        notify(`已停止監控 ${task.user_info.name}`, 'info');
      } else {
        await api.startTask(rid);
        notify(`已啟動監控 ${task.user_info.name}`, 'success');
      }
    });
  };

  const handleToggleRecorder = (task: TaskData) => {
    const rid = task.room_info.room_id;
    const enabled = task.task_status.recorder_enabled;
    void withRoomBusy(rid, async () => {
      if (enabled) {
        await api.disableRecorder(rid);
        notify(`已關閉 ${task.user_info.name} 的自動錄製`, 'info');
      } else {
        await api.enableRecorder(rid);
        notify(`已開啟 ${task.user_info.name} 的自動錄製`, 'success');
      }
    });
  };

  const handleRefreshRoomInfo = (task: TaskData) => {
    const rid = task.room_info.room_id;
    void withRoomBusy(rid, async () => {
      await api.updateTaskInfo(rid);
      notify(`已刷新 ${task.user_info.name} 的直播資訊`, 'success');
    });
  };

  const handleCut = (task: TaskData) => {
    const rid = task.room_info.room_id;
    void withRoomBusy(rid, async () => {
      await api.cutStream(rid);
      notify(`已觸發 ${task.user_info.name} 手動分段`, 'success');
    });
  };

  const handleConfirmSkipLive = async (
    task: TaskData,
    deleteFiles: boolean,
    autoResumeOnTitleChange: boolean
  ) => {
    const rid = task.room_info.room_id;
    setSkipSubmitting(true);
    try {
      const res = await api.skipCurrentLive(
        rid,
        deleteFiles,
        autoResumeOnTitleChange
      );
      const deletedCount = res.data?.deleted_files?.length ?? 0;
      const failedCount = res.data?.failed_deletes?.length ?? 0;
      if (!deleteFiles) {
        notify(
          `已停止 ${task.user_info.name} 本場後續錄製並保留已錄檔案（將自動轉檔且背景續收彈幕）`,
          'success'
        );
      } else if (failedCount > 0) {
        notify(
          `已跳過 ${task.user_info.name} 本場錄製（已清理 ${deletedCount} 個檔案，另有 ${failedCount} 個刪除失敗）`,
          'warning'
        );
      } else if (deletedCount > 0) {
        notify(
          `已跳過 ${task.user_info.name} 本場錄製並清理 ${deletedCount} 個半成品檔案`,
          'success'
        );
      } else {
        notify(`已設定 ${task.user_info.name} 本場不錄，下次開播將自動恢復`, 'success');
      }
      setSkipConfirmTask(null);
      await refreshTasks();
    } catch (err) {
      notify(err instanceof Error ? err.message : '設定本場不錄失敗', 'error');
    } finally {
      setSkipSubmitting(false);
    }
  };

  const handleResumeSkippedLive = (task: TaskData) => {
    const rid = task.room_info.room_id;
    void withRoomBusy(rid, async () => {
      const res = await api.cancelSkipCurrentLive(rid);
      notify(
        res.data?.resumed_recording
          ? `已取消 ${task.user_info.name} 本場跳過並恢復錄製`
          : `已取消 ${task.user_info.name} 的本場跳過狀態`,
        'success'
      );
    });
  };

  const handleRemoveImmediate = (task: TaskData) => {
    const rid = task.room_info.room_id;
    void withRoomBusy(rid, async () => {
      await api.removeTask(rid);
      notify(`已刪除房間 ${task.user_info.name} (#${rid})`, 'success');
    });
  };

  const handleReloadPage = () => {
    window.location.reload();
  };

  const handleStartAll = async () => {
    try {
      await api.startAllTasks();
      await refreshTasks();
      notify('已啟動全部房間監控', 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : '啟動全部失敗', 'error');
    }
  };

  const handleStopAll = async () => {
    try {
      await api.stopAllTasks(false);
      await refreshTasks();
      notify('已送出停止全部監控指令', 'info');
    } catch (err) {
      notify(err instanceof Error ? err.message : '停止全部失敗', 'error');
    }
  };

  const counts = useMemo(() => {
    let living = 0;
    let recording = 0;
    let preparing = 0;
    let stopped = 0;
    for (const t of tasks) {
      if (t.room_info.live_status === 1) living += 1;
      else preparing += 1;
      if (isActiveStatus(t)) recording += 1;
      if (t.task_status.running_status === 'stopped' || !t.task_status.monitor_enabled) {
        stopped += 1;
      }
    }
    return { all: tasks.length, living, recording, preparing, stopped };
  }, [tasks]);

  // Strictly preserve original API / settings.toml order within active and idle groups
  const { activeTasks, idleTasks, listTasks } = useMemo(() => {
    const kw = query.trim().toLowerCase();
    const filtered = tasks.filter((t) => {
      if (filter === 'living' && t.room_info.live_status !== 1) return false;
      if (filter === 'recording' && !isActiveStatus(t)) return false;
      if (filter === 'preparing' && t.room_info.live_status === 1) return false;
      if (
        filter === 'stopped' &&
        t.task_status.running_status !== 'stopped' &&
        t.task_status.monitor_enabled
      ) {
        return false;
      }

      if (!kw) return true;
      return (
        t.user_info.name.toLowerCase().includes(kw) ||
        String(t.room_info.room_id).includes(kw) ||
        String(t.room_info.short_room_id).includes(kw) ||
        t.room_info.title.toLowerCase().includes(kw) ||
        t.task_status.stream_host.toLowerCase().includes(kw)
      );
    });

    const active = filtered.filter(isActiveStatus);
    const idle = filtered.filter((t) => !isActiveStatus(t));

    const orderedActive = reversed ? active.slice().reverse() : active;
    const orderedIdle = reversed ? idle.slice().reverse() : idle;

    return {
      activeTasks: orderedActive,
      idleTasks: orderedIdle,
      listTasks: [...orderedActive, ...orderedIdle],
    };
  }, [tasks, filter, query, reversed]);

  const actionHandlers = {
    busyRoomIds,
    onToggleMonitor: handleToggleMonitor,
    onToggleRecorder: handleToggleRecorder,
    onRefreshRoomInfo: handleRefreshRoomInfo,
    onCut: handleCut,
    onRequestSkipLive: (task: TaskData) => setSkipConfirmTask(task),
    onResumeSkippedLive: handleResumeSkippedLive,
    onOpenSettings: (task: TaskData) =>
      setSettingsTarget({
        roomId: task.room_info.room_id,
        label: `${task.user_info.name} (#${task.room_info.room_id})`,
      }),
    onViewLogs: (roomId: number) => navigate(`/logs?q=${roomId}`),
    onRemoveImmediate: handleRemoveImmediate,
  };

  const filterButtons: ReadonlyArray<{ key: FilterTab; label: string; count: number }> = [
    { key: 'all', label: '全部', count: counts.all },
    { key: 'recording', label: '錄製 / 後處理', count: counts.recording },
    { key: 'living', label: '直播中', count: counts.living },
    { key: 'preparing', label: '未開播', count: counts.preparing },
    { key: 'stopped', label: '已停止', count: counts.stopped },
  ];

  return (
    <div>
      <h1 className="visually-hidden">盯台總覽</h1>

      {/* Postprocess Failed Banner */}
      {failedItems.length > 0 && (
        <div
          role="alert"
          className="mb-4 rounded-lg border"
          style={{
            borderColor: 'var(--danger)',
            background: 'var(--danger-soft)',
          }}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-xs">
            <div className="flex items-center gap-2 font-semibold" style={{ color: 'var(--danger)' }}>
              <AlertTriangle aria-hidden="true" className="h-4 w-4 shrink-0" />
              <span>有 {failedItems.length} 筆轉檔失敗項目</span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setFailedExpanded((v) => !v)}
                className="inline-flex min-h-[36px] cursor-pointer items-center gap-1 rounded-md border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] sm:h-7 sm:min-h-0"
                style={{
                  borderColor: 'var(--border-strong)',
                  background: 'var(--bg-surface)',
                  color: 'var(--text-primary)',
                }}
              >
                {failedExpanded ? (
                  <>
                    <ChevronUp aria-hidden="true" className="h-3.5 w-3.5" />
                    收合明細
                  </>
                ) : (
                  <>
                    <ChevronDown aria-hidden="true" className="h-3.5 w-3.5" />
                    展開明細
                  </>
                )}
              </button>
              <button
                type="button"
                disabled={retryingAll || retryingId !== null}
                onClick={() => void handleRetryAllFailed()}
                className="inline-flex min-h-[36px] cursor-pointer items-center gap-1 rounded-md px-2.5 text-xs font-semibold text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50 sm:h-7 sm:min-h-0"
                style={{ background: 'var(--danger)' }}
              >
                <RotateCcw
                  aria-hidden="true"
                  className={`h-3.5 w-3.5 ${retryingAll ? 'animate-spin' : ''}`}
                />
                {retryingAll ? '重試中...' : '全部重試'}
              </button>
            </div>
          </div>

          {failedExpanded && (
            <div
              className="divide-y border-t"
              style={{
                borderColor: 'var(--border-subtle)',
                background: 'var(--bg-surface)',
              }}
            >
              {failedItems.map((item) => {
                const roomName = roomNameMap.get(item.room_id);
                const isRetrying = retryingId === item.id;
                return (
                  <div
                    key={item.id}
                    className="flex flex-col gap-2 px-3.5 py-2.5 text-xs sm:flex-row sm:items-center sm:justify-between"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className="font-mono-num rounded px-1.5 py-0.5 text-xs font-medium"
                          style={{
                            background: 'var(--bg-subtle)',
                            color: 'var(--text-secondary)',
                          }}
                        >
                          {roomName ? `${roomName} (#${item.room_id})` : `#${item.room_id}`}
                        </span>
                        <span
                          className="font-mono-num max-w-full break-all font-medium sm:truncate"
                          style={{ color: 'var(--text-primary)' }}
                          title={item.source_path}
                        >
                          {basename(item.source_path)}
                        </span>
                      </div>
                      <div className="break-words" style={{ color: 'var(--danger)' }}>
                        {item.error || '未記錄錯誤訊息'}
                      </div>
                    </div>

                    <button
                      type="button"
                      disabled={retryingAll || isRetrying}
                      onClick={() => void handleRetrySingleFailed(item)}
                      className="inline-flex min-h-[36px] shrink-0 cursor-pointer items-center gap-1 self-start rounded-md border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50 sm:h-7 sm:min-h-0 sm:self-center"
                      style={{
                        borderColor: 'var(--border-strong)',
                        color: 'var(--text-primary)',
                      }}
                    >
                      <RotateCcw
                        aria-hidden="true"
                        className={`h-3 w-3 ${isRetrying ? 'animate-spin' : ''}`}
                      />
                      {isRetrying ? '重試中...' : '重試'}
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* Flat, clean toolbar */}
      <search
        aria-label="房間篩選與操作工具列"
        className="mb-4 flex flex-col gap-2.5 border-b pb-3 lg:flex-row lg:flex-wrap lg:items-center lg:justify-between lg:gap-3"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        {/* Filter tabs */}
        <div className="no-scrollbar flex flex-nowrap items-center gap-1 overflow-x-auto pb-0.5 sm:flex-wrap sm:overflow-visible sm:pb-0">
          {filterButtons.map((btn) => {
            const active = filter === btn.key;
            return (
              <button
                key={btn.key}
                type="button"
                aria-pressed={active}
                onClick={() => setFilter(btn.key)}
                className="flex min-h-[38px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors sm:min-h-0"
                style={{
                  background: active ? 'var(--bg-hover)' : 'transparent',
                  color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                }}
              >
                <span>{btn.label}</span>
                <span className="font-mono-num" style={{ color: 'var(--text-muted)' }}>
                  {btn.count}
                </span>
              </button>
            );
          })}
        </div>

        {/* Right controls */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-full sm:w-auto">
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2"
              style={{ color: 'var(--text-muted)' }}
            />
            <label htmlFor="room-search-input" className="visually-hidden">
              搜尋主播、房間號、標題或線路主機
            </label>
            <input
              id="room-search-input"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜尋主播 / 房號 / 線路..."
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              className="h-10 w-full rounded-md border pr-2.5 pl-8 text-xs sm:h-8 sm:w-56"
              style={{
                background: 'var(--bg-surface)',
                borderColor: 'var(--border-subtle)',
                color: 'var(--text-primary)',
              }}
            />
          </div>

          <button
            type="button"
            aria-pressed={reversed}
            onClick={() => setReversed((v) => !v)}
            title="反轉排列順序"
            className="flex h-9 items-center gap-1 rounded-md border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] sm:h-8"
            style={{
              borderColor: reversed ? 'var(--border-strong)' : 'var(--border-subtle)',
              background: reversed ? 'var(--bg-hover)' : 'var(--bg-surface)',
              color: reversed ? 'var(--text-primary)' : 'var(--text-secondary)',
            }}
          >
            <ArrowUpDown aria-hidden="true" className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">反轉</span>
          </button>

          <button
            type="button"
            onClick={handleReloadPage}
            title="重新整理網頁"
            className="flex h-9 items-center gap-1 rounded-md border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] sm:h-8"
            style={{
              borderColor: 'var(--border-subtle)',
              background: 'var(--bg-surface)',
              color: 'var(--text-secondary)',
            }}
          >
            <RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />
            <span className="hidden md:inline">刷新網頁</span>
          </button>

          <Link
            to="/inspector"
            title="影片體檢與雙檔比對"
            className="flex h-9 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium no-underline transition-colors hover:bg-[var(--bg-hover)] sm:h-8"
            style={{
              borderColor: 'var(--border-subtle)',
              background: 'var(--bg-surface)',
              color: 'var(--text-primary)',
            }}
          >
            <Scale aria-hidden="true" className="h-3.5 w-3.5" style={{ color: 'var(--accent)' }} />
            <span className="hidden sm:inline">影片體檢</span>
          </Link>

          <div
            className="hidden items-center overflow-hidden rounded-md border xl:flex"
            style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}
          >
            <button
              type="button"
              onClick={handleStartAll}
              title="啟動全部房間監控"
              className="flex h-8 items-center gap-1 px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
              style={{ color: 'var(--text-secondary)' }}
            >
              <Play aria-hidden="true" className="h-3 w-3" style={{ color: 'var(--ok)' }} />
              全啟
            </button>
            <span className="h-4 w-px" style={{ background: 'var(--border-subtle)' }} />
            <button
              type="button"
              onClick={handleStopAll}
              title="停止全部房間監控"
              className="flex h-8 items-center gap-1 px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
              style={{ color: 'var(--text-secondary)' }}
            >
              <Square aria-hidden="true" className="h-3 w-3" />
              全停
            </button>
          </div>

          {/* View mode switcher */}
          <div
            role="group"
            aria-label="視圖模式切換"
            className="flex items-center rounded-md border p-0.5"
            style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}
          >
            <button
              type="button"
              aria-pressed={viewMode === 'cards'}
              onClick={() => changeViewMode('cards')}
              title="狀態分區卡片視圖"
              className="flex h-8 items-center gap-1 rounded px-2 text-xs font-medium transition-colors sm:h-7"
              style={{
                background: viewMode === 'cards' ? 'var(--bg-hover)' : 'transparent',
                color: viewMode === 'cards' ? 'var(--text-primary)' : 'var(--text-muted)',
              }}
            >
              <LayoutGrid aria-hidden="true" className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">卡片</span>
            </button>
            <button
              type="button"
              aria-pressed={viewMode === 'list'}
              onClick={() => changeViewMode('list')}
              title="精簡清單視圖（含線路與格式）"
              className="flex h-8 items-center gap-1 rounded px-2 text-xs font-medium transition-colors sm:h-7"
              style={{
                background: viewMode === 'list' ? 'var(--bg-hover)' : 'transparent',
                color: viewMode === 'list' ? 'var(--text-primary)' : 'var(--text-muted)',
              }}
            >
              <List aria-hidden="true" className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">清單</span>
            </button>
          </div>

          <button
            type="button"
            onClick={() => setAddOpen(true)}
            className="ml-auto flex h-9 items-center gap-1 rounded-md px-3 text-xs font-semibold transition-opacity hover:opacity-90 sm:ml-0 sm:h-8"
            style={{
              background: 'var(--primary-btn)',
              color: 'var(--primary-btn-text)',
            }}
          >
            <Plus aria-hidden="true" className="h-3.5 w-3.5" />
            新增房間
          </button>
        </div>
      </search>

      {/* Main Content */}
      {loading && tasks.length === 0 ? (
        <div className="py-16 text-center text-sm" style={{ color: 'var(--text-muted)' }}>
          正在載入監控房間列表...
        </div>
      ) : !connected && tasks.length === 0 ? (
        <div
          className="rounded-lg border py-14 text-center text-sm"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-subtle)',
            color: 'var(--text-secondary)',
          }}
        >
          無法連線至本機 blrec 服務，請確認後端程式已啟動。
        </div>
      ) : listTasks.length === 0 ? (
        <div
          className="rounded-lg border py-14 text-center text-sm"
          style={{
            background: 'var(--bg-surface)',
            borderColor: 'var(--border-subtle)',
            color: 'var(--text-muted)',
          }}
        >
          {tasks.length === 0
            ? '尚未新增任何監控房間，點擊右上角「新增房間」開始。'
            : '沒有符合目前篩選條件的房間。'}
        </div>
      ) : viewMode === 'list' ? (
        <TaskTable tasks={listTasks} {...actionHandlers} />
      ) : (
        <div className="space-y-6">
          {activeTasks.length > 0 && (
            <section>
              <div className="mb-3 flex items-center gap-2">
                <h2 className="text-sm font-semibold">錄製與後處理中</h2>
                <span className="font-mono-num text-xs" style={{ color: 'var(--text-muted)' }}>
                  {activeTasks.length}
                </span>
              </div>
              <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                {activeTasks.map((task) => (
                  <TaskCard
                    key={task.room_info.room_id}
                    task={task}
                    variant="featured"
                    {...actionHandlers}
                  />
                ))}
              </div>
            </section>
          )}

          {idleTasks.length > 0 && (
            <section>
              <div className="mb-3 flex items-center gap-2">
                <h2 className="text-sm font-semibold" style={{ color: 'var(--text-secondary)' }}>
                  監控待機與已停止
                </h2>
                <span className="font-mono-num text-xs" style={{ color: 'var(--text-muted)' }}>
                  {idleTasks.length}
                </span>
              </div>
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                {idleTasks.map((task) => (
                  <TaskCard
                    key={task.room_info.room_id}
                    task={task}
                    variant="compact"
                    {...actionHandlers}
                  />
                ))}
              </div>
            </section>
          )}
        </div>
      )}

      <AddTaskModal
        open={addOpen}
        onClose={() => setAddOpen(false)}
        onAdded={() => void refreshTasks()}
      />

      <TaskSettingsModal
        roomId={settingsTarget?.roomId ?? null}
        roomLabel={settingsTarget?.label ?? ''}
        onClose={closeSettingsModal}
        onSaved={handleSettingsSaved}
      />

      <SkipLiveConfirmModal
        task={skipConfirmTask}
        submitting={skipSubmitting}
        onClose={() => setSkipConfirmTask(null)}
        onConfirm={(task, deleteFiles, autoResumeOnTitleChange) =>
          void handleConfirmSkipLive(task, deleteFiles, autoResumeOnTitleChange)
        }
      />
    </div>
  );
}
