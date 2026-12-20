import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { api, resolveWsUrl } from '../api/client';
import type { AppStatus, LogEntry, TaskData } from '../types/api';

export interface AlertItem {
  id: string;
  ts: string;
  level: string;
  room_id: string;
  text: string;
  source: 'log' | 'exception';
}

interface LiveMonitorContextValue {
  tasks: TaskData[];
  appStatus: AppStatus | null;
  alerts: AlertItem[];
  unreadAlertCount: number;
  hasUnreadErrorAlert: boolean;
  seenAlertIds: ReadonlySet<string>;
  loading: boolean;
  connected: boolean;
  lastUpdatedAt: number | null;
  recordingCount: number;
  postprocessingCount: number;
  totalRecRate: number;
  refreshTasks: () => Promise<void>;
  refreshAlerts: () => Promise<void>;
  markAllAlertsRead: () => void;
  clearAllAlerts: () => void;
  clearExceptionAlerts: () => void;
}

const SEEN_ALERTS_KEY = 'blrec_seen_alerts_v1';
const DISMISSED_ALERTS_KEY = 'blrec_dismissed_alerts_v1';
const MAX_STORED_ALERT_KEYS = 200;

function loadStoredKeySet(storageKey: string): Set<string> {
  try {
    const raw = localStorage.getItem(storageKey);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      return new Set(parsed.filter((v): v is string => typeof v === 'string'));
    }
  } catch {
    // ignore storage errors
  }
  return new Set();
}

function saveStoredKeySet(storageKey: string, keys: Set<string>): void {
  try {
    const arr = Array.from(keys).slice(-MAX_STORED_ALERT_KEYS);
    localStorage.setItem(storageKey, JSON.stringify(arr));
  } catch {
    // ignore storage errors
  }
}

const LiveMonitorContext = createContext<LiveMonitorContextValue | null>(null);

function extractRoomIdFromText(text: string): string {
  const m = text.match(/\b(\d{4,10})\b/);
  return m ? m[1] : '';
}

function nowTimeString(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function LiveMonitorProvider({ children }: { children: ReactNode }) {
  const [tasks, setTasks] = useState<TaskData[]>([]);
  const [appStatus, setAppStatus] = useState<AppStatus | null>(null);
  const [logAlerts, setLogAlerts] = useState<AlertItem[]>([]);
  const [wsExceptions, setWsExceptions] = useState<AlertItem[]>([]);
  const [seenAlertIds, setSeenAlertIds] = useState<Set<string>>(() =>
    loadStoredKeySet(SEEN_ALERTS_KEY)
  );
  const [dismissedAlertIds, setDismissedAlertIds] = useState<Set<string>>(() =>
    loadStoredKeySet(DISMISSED_ALERTS_KEY)
  );
  const [loading, setLoading] = useState(true);
  const [connected, setConnected] = useState(true);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<number | null>(null);
  const mountedRef = useRef(true);
  const tasksInFlightRef = useRef(false);
  const resetTaskPollRef = useRef<(() => void) | null>(null);

  const refreshTasks = useCallback(async () => {
    if (tasksInFlightRef.current) return;
    tasksInFlightRef.current = true;
    resetTaskPollRef.current?.();
    try {
      const data = await api.getAllTasks();
      if (!mountedRef.current) return;
      setTasks(data);
      setConnected(true);
      setLastUpdatedAt(Date.now());
    } catch {
      if (!mountedRef.current) return;
      setConnected(false);
    } finally {
      tasksInFlightRef.current = false;
      if (mountedRef.current) {
        setLoading(false);
        resetTaskPollRef.current?.();
      }
    }
  }, []);

  const refreshAppStatus = useCallback(async () => {
    try {
      const status = await api.getAppStatus();
      if (!mountedRef.current) return;
      setAppStatus(status);
    } catch {
      // handled by tasks poll connectivity state
    }
  }, []);

  const refreshAlerts = useCallback(async () => {
    try {
      const res = await api.getLogAlerts(15);
      if (!mountedRef.current) return;
      const seenInBatch = new Map<string, number>();
      const mapped: AlertItem[] = res.entries
        .slice(0, 15)
        .map((entry: LogEntry) => {
          const firstLine = entry.text.split('\n')[0] || entry.raw;
          const baseKey = `log|${entry.ts}|${entry.level}|${entry.room_id}|${firstLine.slice(0, 120)}`;
          const dup = seenInBatch.get(baseKey) ?? 0;
          seenInBatch.set(baseKey, dup + 1);
          return {
            id: dup === 0 ? baseKey : `${baseKey}#${dup}`,
            ts: entry.ts,
            level: entry.level,
            room_id: entry.room_id,
            text: firstLine,
            source: 'log',
          };
        });
      setLogAlerts(mapped);
    } catch {
      // keep existing alerts on transient failure
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    void refreshTasks();
    void refreshAppStatus();
    void refreshAlerts();

    let taskTimer: number | null = null;
    const scheduleTaskPoll = () => {
      if (taskTimer !== null) {
        window.clearTimeout(taskTimer);
        taskTimer = null;
      }
      if (!mountedRef.current) return;
      const delay = hasPostprocessingRef.current ? 1200 : 1500;
      taskTimer = window.setTimeout(async () => {
        taskTimer = null;
        if (document.visibilityState === 'visible') {
          await refreshTasks();
        } else if (mountedRef.current) {
          scheduleTaskPoll();
        }
      }, delay);
    };
    resetTaskPollRef.current = scheduleTaskPoll;
    scheduleTaskPoll();

    const statusTimer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void refreshAppStatus();
      }
    }, 2500);

    const alertTimer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void refreshAlerts();
      }
    }, 6000);

    const onVisibility = () => {
      if (document.visibilityState === 'visible') {
        void refreshTasks();
        void refreshAppStatus();
      }
    };
    document.addEventListener('visibilitychange', onVisibility);

    return () => {
      mountedRef.current = false;
      resetTaskPollRef.current = null;
      if (taskTimer !== null) window.clearTimeout(taskTimer);
      window.clearInterval(statusTimer);
      window.clearInterval(alertTimer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [refreshTasks, refreshAppStatus, refreshAlerts]);

  // WebSocket for live events (triggers immediate task refresh on state transitions)
  useEffect(() => {
    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let debounceTimer: number | null = null;
    let closedByCleanup = false;
    let refreshQueued = false;

    const connect = () => {
      try {
        ws = new WebSocket(resolveWsUrl('/ws/v1/events'));
      } catch {
        return;
      }
      ws.onmessage = () => {
        if (refreshQueued) return;
        refreshQueued = true;
        debounceTimer = window.setTimeout(() => {
          debounceTimer = null;
          refreshQueued = false;
          void refreshTasks();
        }, 250);
      };
      ws.onclose = () => {
        if (!closedByCleanup) {
          reconnectTimer = window.setTimeout(connect, 4000);
        }
      };
      ws.onerror = () => {
        ws?.close();
      };
    };

    connect();
    return () => {
      closedByCleanup = true;
      if (debounceTimer !== null) window.clearTimeout(debounceTimer);
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      ws?.close();
    };
  }, [refreshTasks]);

  // WebSocket for live exceptions
  useEffect(() => {
    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let closedByCleanup = false;

    const connect = () => {
      try {
        ws = new WebSocket(resolveWsUrl('/ws/v1/exceptions'));
      } catch {
        return;
      }
      ws.onmessage = (evt) => {
        const raw = typeof evt.data === 'string' ? evt.data.trim() : '';
        if (!raw) return;
        const firstLine = raw.split('\n').filter(Boolean).pop() || raw.slice(0, 180);
        const item: AlertItem = {
          id: `exc-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
          ts: nowTimeString(),
          level: 'ERROR',
          room_id: extractRoomIdFromText(raw),
          text: firstLine,
          source: 'exception',
        };
        setWsExceptions((prev) => [item, ...prev].slice(0, 10));
      };
      ws.onclose = () => {
        if (!closedByCleanup) {
          reconnectTimer = window.setTimeout(connect, 5000);
        }
      };
      ws.onerror = () => {
        ws?.close();
      };
    };

    connect();
    return () => {
      closedByCleanup = true;
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      ws?.close();
    };
  }, []);

  const clearExceptionAlerts = useCallback(() => {
    setWsExceptions([]);
  }, []);

  const alerts = useMemo(() => {
    return [...wsExceptions, ...logAlerts]
      .filter((a) => !dismissedAlertIds.has(a.id))
      .slice(0, 15);
  }, [wsExceptions, logAlerts, dismissedAlertIds]);

  const { unreadAlertCount, hasUnreadErrorAlert } = useMemo(() => {
    let unread = 0;
    let hasErr = false;
    for (const a of alerts) {
      if (!seenAlertIds.has(a.id)) {
        unread += 1;
        if (a.level === 'ERROR' || a.level === 'CRITICAL') {
          hasErr = true;
        }
      }
    }
    return { unreadAlertCount: unread, hasUnreadErrorAlert: hasErr };
  }, [alerts, seenAlertIds]);

  const markAllAlertsRead = useCallback(() => {
    setSeenAlertIds((prev) => {
      let changed = false;
      const next = new Set(prev);
      for (const a of alerts) {
        if (!next.has(a.id)) {
          next.add(a.id);
          changed = true;
        }
      }
      if (!changed) return prev;
      saveStoredKeySet(SEEN_ALERTS_KEY, next);
      return next;
    });
  }, [alerts]);

  const clearAllAlerts = useCallback(() => {
    setWsExceptions([]);
    setDismissedAlertIds((prev) => {
      const next = new Set(prev);
      for (const a of logAlerts) {
        next.add(a.id);
      }
      saveStoredKeySet(DISMISSED_ALERTS_KEY, next);
      return next;
    });
    setSeenAlertIds((prev) => {
      const next = new Set(prev);
      for (const a of logAlerts) {
        next.add(a.id);
      }
      saveStoredKeySet(SEEN_ALERTS_KEY, next);
      return next;
    });
  }, [logAlerts]);

  const hasPostprocessingRef = useRef(false);

  const { recordingCount, postprocessingCount, totalRecRate } = useMemo(() => {
    let rec = 0;
    let post = 0;
    let rate = 0;
    for (const t of tasks) {
      const st = t.task_status;
      if (st.running_status === 'recording') {
        rec += 1;
        if (Number.isFinite(st.rec_rate) && st.rec_rate > 0) {
          rate += st.rec_rate;
        }
      }
      if (
        st.running_status === 'remuxing' ||
        st.running_status === 'injecting' ||
        st.postprocessor_status === 'remuxing' ||
        st.postprocessor_status === 'injecting'
      ) {
        post += 1;
      }
    }
    return { recordingCount: rec, postprocessingCount: post, totalRecRate: rate };
  }, [tasks]);

  hasPostprocessingRef.current = postprocessingCount > 0;

  return (
    <LiveMonitorContext.Provider
      value={{
        tasks,
        appStatus,
        alerts,
        unreadAlertCount,
        hasUnreadErrorAlert,
        seenAlertIds,
        loading,
        connected,
        lastUpdatedAt,
        recordingCount,
        postprocessingCount,
        totalRecRate,
        refreshTasks,
        refreshAlerts,
        markAllAlertsRead,
        clearAllAlerts,
        clearExceptionAlerts,
      }}
    >
      {children}
    </LiveMonitorContext.Provider>
  );
}

export function useLiveMonitor(): LiveMonitorContextValue {
  const ctx = useContext(LiveMonitorContext);
  if (!ctx) throw new Error('useLiveMonitor must be used inside LiveMonitorProvider');
  return ctx;
}
