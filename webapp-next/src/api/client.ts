import type {
  AppInfo,
  AppStatus,
  CookieStatus,
  DanmakuFileDetail,
  HistoryMetricsResponse,
  HistorySessionDetail,
  HistorySessionsResponse,
  InspectorCompareResult,
  InspectorMpvPreviewResponse,
  InspectorRecycleResponse,
  InspectorScanPairsResponse,
  LogAlertsResponse,
  LogFilesResponse,
  LogTailResponse,
  ManualMergeJob,
  ManualMergeJobsResponse,
  ManualRemuxJob,
  ManualRemuxJobsResponse,
  MergeProbeResponse,
  MergeScanResponse,
  PostprocessFailedItem,
  PostprocessRetryAllData,
  RemuxScanResponse,
  ResponseMessage,
  RoomCustomOptionsResponse,
  Settings,
  SkipCurrentLiveData,
  StreamProfile,
  StreamerAudienceSearchResponse,
  StreamerHistoryResponse,
  TaskData,
  TaskOptions,
  TaskParam,
  UpdateSettingsData,
  UpdateStatus,
  VideoFileDetail,
} from '../types/api';

export class ApiError extends Error {
  status: number;
  detail?: unknown;

  constructor(message: string, status: number, detail?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

function resolveApiUrl(path: string): string {
  const clean = path.replace(/^\/+/, '');
  return new URL(clean, document.baseURI).toString();
}

export const API_KEY_STORAGE_KEY = 'app-api-key';
export const API_KEY_CHANGED_EVENT = 'blrec:api-key-changed';
const TASKS_PAGE_SIZE = 100;
// shortcut: max 20 pages (2000 rooms) to guard against runaway pagination; upgrade if total rooms > 2000 or backend adds cursor/all endpoint
const MAX_TASKS_PAGES = 20;

export function getStoredApiKey(): string {
  try {
    return localStorage.getItem(API_KEY_STORAGE_KEY) || '';
  } catch {
    return '';
  }
}

export function setStoredApiKey(apiKey: string): void {
  try {
    if (apiKey) {
      localStorage.setItem(API_KEY_STORAGE_KEY, apiKey);
    } else {
      localStorage.removeItem(API_KEY_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors
  }
  window.dispatchEvent(new CustomEvent(API_KEY_CHANGED_EVENT));
}

export function resolveWsUrl(path: string): string {
  const url = new URL(resolveApiUrl(path));
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  const apiKey = getStoredApiKey();
  if (apiKey && !url.searchParams.has('api_key')) {
    url.searchParams.set('api_key', apiKey);
  }
  return url.toString();
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const apiKey = getStoredApiKey();
  const res = await fetch(resolveApiUrl(path), {
    ...init,
    headers: {
      ...(apiKey ? { 'X-API-KEY': apiKey } : {}),
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init?.headers ?? {}),
    },
  });

  if (res.status === 204) {
    return undefined as T;
  }

  const text = await res.text();
  let parsed: unknown = undefined;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = text;
    }
  }

  if (!res.ok) {
    let msg = `請求失敗 (${res.status})`;
    if (parsed && typeof parsed === 'object') {
      const rec = parsed as Record<string, unknown>;
      if (typeof rec.message === 'string' && rec.message) msg = rec.message;
      else if (typeof rec.detail === 'string' && rec.detail) msg = rec.detail;
      else if (Array.isArray(rec.detail) && rec.detail.length > 0) {
        const first = rec.detail[0] as Record<string, unknown>;
        msg = typeof first?.msg === 'string' ? first.msg : JSON.stringify(rec.detail);
      }
    }
    throw new ApiError(msg, res.status, parsed);
  }

  return parsed as T;
}

export const api = {
  /* App */
  getAppStatus: () => request<AppStatus>('/api/v1/app/status'),
  getAppInfo: () => request<AppInfo>('/api/v1/app/info'),
  restartApp: () => request<ResponseMessage>('/api/v1/app/restart', { method: 'POST' }),
  exitApp: () => request<void>('/api/v1/app/exit', { method: 'POST' }),

  /* Update */
  getLatestVersion: () => request<string>('/api/v1/update/version/latest'),
  getUpdateStatus: () => request<UpdateStatus>('/api/v1/update/status'),
  checkUpdate: () => request<UpdateStatus>('/api/v1/update/check', { method: 'POST' }),
  applyUpdate: (mode: 'now' | 'on_idle') =>
    request<UpdateStatus>('/api/v1/update/apply', {
      method: 'POST',
      body: JSON.stringify({ mode }),
    }),
  cancelUpdate: () => request<UpdateStatus>('/api/v1/update/cancel', { method: 'POST' }),
  patchUpdateSettings: (payload: Partial<UpdateSettingsData>) =>
    request<UpdateStatus>('/api/v1/update/settings', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  /* Tasks */
  getAllTasks: async (): Promise<TaskData[]> => {
    const all: TaskData[] = [];
    const seenRoomIds = new Set<number>();
    for (let page = 1; page <= MAX_TASKS_PAGES; page += 1) {
      const batch = await request<TaskData[]>(
        `/api/v1/tasks/data?page=${page}&size=${TASKS_PAGE_SIZE}&select=all`
      );
      if (!Array.isArray(batch) || batch.length === 0) break;
      if (page === 1 && batch.length < TASKS_PAGE_SIZE) {
        return batch;
      }
      for (const item of batch) {
        const rid = item?.room_info?.room_id;
        if (typeof rid === 'number') {
          if (seenRoomIds.has(rid)) continue;
          seenRoomIds.add(rid);
        }
        all.push(item);
      }
      if (batch.length < TASKS_PAGE_SIZE) break;
    }
    return all;
  },
  getTaskData: (roomId: number) => request<TaskData>(`/api/v1/tasks/${roomId}/data`),
  getTaskParam: (roomId: number) => request<TaskParam>(`/api/v1/tasks/${roomId}/param`),
  getTaskMetadata: (roomId: number) => request<Record<string, unknown>>(`/api/v1/tasks/${roomId}/metadata`),
  getTaskProfile: (roomId: number) => request<StreamProfile>(`/api/v1/tasks/${roomId}/profile`),
  getTaskVideos: (roomId: number) => request<VideoFileDetail[]>(`/api/v1/tasks/${roomId}/videos`),
  getTaskDanmakus: (roomId: number) => request<DanmakuFileDetail[]>(`/api/v1/tasks/${roomId}/danmakus`),

  updateAllTaskInfos: () => request<ResponseMessage>('/api/v1/tasks/info', { method: 'POST' }),
  updateTaskInfo: (roomId: number) => request<ResponseMessage>(`/api/v1/tasks/${roomId}/info`, { method: 'POST' }),

  addTask: (roomId: number) =>
    request<ResponseMessage<{ room_id: number }>>(`/api/v1/tasks/${roomId}`, { method: 'POST' }),
  removeTask: (roomId: number) =>
    request<ResponseMessage>(`/api/v1/tasks/${roomId}`, { method: 'DELETE' }),

  startTask: (roomId: number) =>
    request<ResponseMessage>(`/api/v1/tasks/${roomId}/start`, { method: 'POST' }),
  stopTask: (roomId: number, force = false) =>
    request<ResponseMessage>(`/api/v1/tasks/${roomId}/stop`, {
      method: 'POST',
      body: JSON.stringify({ force, background: true }),
    }),
  startAllTasks: () => request<ResponseMessage>('/api/v1/tasks/start', { method: 'POST' }),
  stopAllTasks: (force = false) =>
    request<ResponseMessage>('/api/v1/tasks/stop', {
      method: 'POST',
      body: JSON.stringify({ force, background: true }),
    }),

  enableRecorder: (roomId: number) =>
    request<ResponseMessage>(`/api/v1/tasks/${roomId}/recorder/enable`, { method: 'POST' }),
  disableRecorder: (roomId: number, force = false) =>
    request<ResponseMessage>(`/api/v1/tasks/${roomId}/recorder/disable`, {
      method: 'POST',
      body: JSON.stringify({ force, background: true }),
    }),

  cutStream: (roomId: number) =>
    request<ResponseMessage>(`/api/v1/tasks/${roomId}/cut`, { method: 'POST' }),

  getRoomCustomOptions: (roomId: number) =>
    request<RoomCustomOptionsResponse>(`/api/v1/tasks/${roomId}/options`),

  skipCurrentLive: (
    roomId: number,
    deleteFiles = true,
    autoResumeOnTitleChange = true
  ) =>
    request<ResponseMessage<SkipCurrentLiveData>>(
      `/api/v1/tasks/${roomId}/skip-current-live`,
      {
        method: 'POST',
        body: JSON.stringify({
          delete_files: deleteFiles,
          auto_resume_on_title_change: autoResumeOnTitleChange,
        }),
      }
    ),
  cancelSkipCurrentLive: (roomId: number) =>
    request<ResponseMessage<SkipCurrentLiveData>>(
      `/api/v1/tasks/${roomId}/skip-current-live`,
      { method: 'DELETE' }
    ),

  scanRemuxFiles: (dir: string, recursive = false, limit = 200) => {
    const qs = new URLSearchParams({
      dir,
      recursive: String(recursive),
      limit: String(limit),
    });
    return request<RemuxScanResponse>(`/api/v1/postprocess/remux/scan?${qs.toString()}`);
  },
  startManualRemux: (payload: {
    source_path: string;
    output_dir?: string;
    delete_source?: boolean;
    overwrite?: boolean;
  }) =>
    request<ManualRemuxJob>('/api/v1/postprocess/remux', {
      method: 'POST',
      body: JSON.stringify({
        source_path: payload.source_path,
        output_dir: payload.output_dir ?? '',
        delete_source: payload.delete_source ?? false,
        overwrite: payload.overwrite ?? false,
      }),
    }),
  getManualRemuxJobs: () =>
    request<ManualRemuxJobsResponse>('/api/v1/postprocess/remux/jobs'),

  scanMergeFiles: (dir: string, recursive = false, limit = 200) => {
    const qs = new URLSearchParams({
      dir,
      recursive: String(recursive),
      limit: String(limit),
    });
    return request<MergeScanResponse>(`/api/v1/postprocess/merge/scan?${qs.toString()}`);
  },
  probeMergePlan: (payload: {
    source_paths: string[];
    output_dir?: string;
    output_name?: string;
  }) =>
    request<MergeProbeResponse>('/api/v1/postprocess/merge/probe', {
      method: 'POST',
      body: JSON.stringify({
        source_paths: payload.source_paths,
        output_dir: payload.output_dir ?? '',
        output_name: payload.output_name ?? '',
      }),
    }),
  startManualMerge: (payload: {
    source_paths: string[];
    output_dir?: string;
    output_name?: string;
    merge_danmaku?: boolean;
    overwrite?: boolean;
  }) =>
    request<ManualMergeJob>('/api/v1/postprocess/merge', {
      method: 'POST',
      body: JSON.stringify({
        source_paths: payload.source_paths,
        output_dir: payload.output_dir ?? '',
        output_name: payload.output_name ?? '',
        merge_danmaku: payload.merge_danmaku ?? true,
        overwrite: payload.overwrite ?? false,
      }),
    }),
  getManualMergeJobs: () =>
    request<ManualMergeJobsResponse>('/api/v1/postprocess/merge/jobs'),

  getFailedPostprocessTasks: (roomId?: number) => {
    const query = roomId != null && roomId > 0 ? `?room_id=${roomId}` : '';
    return request<PostprocessFailedItem[]>(`/api/v1/tasks/postprocess/failed${query}`);
  },
  retryPostprocessTask: (itemId: string) =>
    request<ResponseMessage<PostprocessFailedItem>>(
      `/api/v1/tasks/postprocess/failed/${encodeURIComponent(itemId)}/retry`,
      { method: 'POST' }
    ),
  retryAllFailedPostprocessTasks: (roomId?: number) => {
    const query = roomId != null && roomId > 0 ? `?room_id=${roomId}` : '';
    return request<ResponseMessage<PostprocessRetryAllData>>(
      `/api/v1/tasks/postprocess/failed/retry${query}`,
      { method: 'POST' }
    );
  },

  /* Logs */
  getLogFiles: (limit = 50) => request<LogFilesResponse>(`/api/v1/logs/files?limit=${limit}`),
  getLogAlerts: (limit = 15) => request<LogAlertsResponse>(`/api/v1/logs/alerts?limit=${limit}`),
  getLogTail: (params: { file?: string; lines?: number; level?: string; q?: string }) => {
    const qs = new URLSearchParams();
    if (params.file) qs.set('file', params.file);
    if (params.lines) qs.set('lines', String(params.lines));
    if (params.level) qs.set('level', params.level);
    if (params.q) qs.set('q', params.q);
    return request<LogTailResponse>(`/api/v1/logs/tail?${qs.toString()}`);
  },
  openLocalLog: (payload: { mode: 'file' | 'folder'; file?: string }) =>
    request<{ ok: boolean; mode: 'file' | 'folder'; path: string; file: string }>(
      '/api/v1/logs/open',
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),

  /* Settings */
  getSettings: () => request<Settings>('/api/v1/settings'),
  patchSettings: (payload: Record<string, unknown>) =>
    request<Partial<Settings>>('/api/v1/settings', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  getTaskOptions: (roomId: number) => request<TaskOptions>(`/api/v1/settings/tasks/${roomId}`),
  patchTaskOptions: (roomId: number, payload: Partial<TaskOptions>) =>
    request<TaskOptions>(`/api/v1/settings/tasks/${roomId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  /* History & Metrics */
  getHistorySessions: (params?: {
    room_id?: number;
    status?: string;
    days?: number;
    limit?: number;
    offset?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params?.room_id != null && params.room_id > 0) qs.set('room_id', String(params.room_id));
    if (params?.status) qs.set('status', params.status);
    if (params?.days != null && params.days > 0) qs.set('days', String(params.days));
    if (params?.limit != null) qs.set('limit', String(params.limit));
    if (params?.offset != null) qs.set('offset', String(params.offset));
    const query = qs.toString();
    return request<HistorySessionsResponse>(`/api/v1/history/sessions${query ? `?${query}` : ''}`);
  },
  getHistorySessionDetail: (sessionId: number, maxPoints = 240) =>
    request<HistorySessionDetail>(`/api/v1/history/sessions/${sessionId}?max_points=${maxPoints}`),
  getHistoryMetrics: (params?: {
    room_id?: number;
    session_id?: number;
    hours?: number;
    start_ts?: number;
    end_ts?: number;
    max_points?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params?.room_id != null) qs.set('room_id', String(params.room_id));
    if (params?.session_id != null) qs.set('session_id', String(params.session_id));
    if (params?.hours != null) qs.set('hours', String(params.hours));
    if (params?.start_ts != null) qs.set('start_ts', String(params.start_ts));
    if (params?.end_ts != null) qs.set('end_ts', String(params.end_ts));
    if (params?.max_points != null) qs.set('max_points', String(params.max_points));
    const query = qs.toString();
    return request<HistoryMetricsResponse>(`/api/v1/history/metrics${query ? `?${query}` : ''}`);
  },
  getStreamerHistory: (
    roomId: number,
    params?: {
      days?: number;
      limit?: number;
      offset?: number;
      include_danmaku_stats?: boolean;
    }
  ) => {
    const qs = new URLSearchParams();
    if (params?.days != null && params.days > 0) qs.set('days', String(params.days));
    if (params?.limit != null) qs.set('limit', String(params.limit));
    if (params?.offset != null) qs.set('offset', String(params.offset));
    if (params?.include_danmaku_stats != null) {
      qs.set('include_danmaku_stats', String(params.include_danmaku_stats));
    }
    const query = qs.toString();
    return request<StreamerHistoryResponse>(
      `/api/v1/history/streamers/${roomId}${query ? `?${query}` : ''}`
    );
  },
  searchStreamerAudience: (
    roomId: number,
    params: {
      q: string;
      limit_per_session?: number;
      max_sessions?: number;
    }
  ) => {
    const qs = new URLSearchParams();
    qs.set('q', params.q);
    if (params.limit_per_session != null) {
      qs.set('limit_per_session', String(params.limit_per_session));
    }
    if (params.max_sessions != null) {
      qs.set('max_sessions', String(params.max_sessions));
    }
    return request<StreamerAudienceSearchResponse>(
      `/api/v1/history/streamers/${roomId}/audience?${qs.toString()}`
    );
  },

  /* Validation */
  validateDir: (path: string) =>
    request<ResponseMessage>('/api/v1/validation/dir', {
      method: 'POST',
      body: JSON.stringify({ path }),
    }),
  validateCookie: (cookie: string) =>
    request<ResponseMessage<{ mid?: number; uname?: string }>>('/api/v1/validation/cookie', {
      method: 'POST',
      body: JSON.stringify({ cookie }),
    }),
  getCookieStatus: () => request<CookieStatus>('/api/v1/validation/cookie/status'),

  /* Inspector (Dual-file comparison) */
  getInspectorDefaults: () =>
    request<{
      blrec_dir: string;
      mpv_path?: string;
      mpv_resolved?: string;
      mpv_source?: 'setting' | 'env' | 'path' | 'none';
    }>('/api/v1/inspector/defaults'),
  scanInspectorPairs: (params: {
    left_dir: string;
    right_dir?: string;
    max_start_diff_sec?: number;
    limit?: number;
  }) =>
    request<InspectorScanPairsResponse>('/api/v1/inspector/scan-pairs', {
      method: 'POST',
      body: JSON.stringify(params),
    }),
  compareRecordings: (params: {
    left_paths: string[];
    right_paths: string[];
    left_label?: string;
    right_label?: string;
    deep_verify?: boolean;
  }) =>
    request<InspectorCompareResult>('/api/v1/inspector/compare', {
      method: 'POST',
      body: JSON.stringify(params),
    }),
  recycleRecordings: (params: { paths: string[]; include_sidecars?: boolean }) =>
    request<InspectorRecycleResponse>('/api/v1/inspector/recycle', {
      method: 'POST',
      body: JSON.stringify(params),
    }),
  openInspectorMpvPreview: (params: {
    path: string;
    start_sec?: number;
    duration_sec?: number;
    anomalies?: Array<{
      at_sec: number;
      at_hms?: string;
      track?: string;
      kind?: string;
      duration_sec?: number;
      detail?: string;
    }>;
  }) =>
    request<InspectorMpvPreviewResponse>('/api/v1/inspector/mpv-preview', {
      method: 'POST',
      body: JSON.stringify(params),
    }),
};
