export type StreamFormat = 'flv' | 'ts' | 'fmp4';
export type RecordingMode = 'standard' | 'raw';
export type HevcStrategy = 'off' | 'on_bluray' | 'always';
export type QualityNumber = 30000 | 25000 | 20000 | 10000 | 401 | 400 | 250 | 150 | 80;
export type CoverSaveStrategy = 'default' | 'dedup';
export type DeleteStrategy = 'auto' | 'safe' | 'never';
export type LogLevel = 'TRACE' | 'DEBUG' | 'INFO' | 'SUCCESS' | 'WARNING' | 'ERROR' | 'CRITICAL';

export type RunningStatus = 'stopped' | 'waiting' | 'recording' | 'remuxing' | 'injecting';
export type PostprocessorStatus = 'waiting' | 'remuxing' | 'injecting';

export interface ResponseMessage<T = Record<string, unknown>> {
  code: number;
  message: string;
  data?: T;
}

export interface AppStatus {
  cpu_percent: number;
  memory_percent: number;
  num_threads: number;
}

export interface AppInfo {
  name: string;
  version: string;
  pid: number;
  ppid: number;
  create_time: number;
  cwd: string;
  exe: string;
  cmdline: string[];
}

export interface UserInfo {
  name: string;
  gender: string;
  face: string;
  uid: number;
}

export interface RoomInfo {
  uid: number;
  room_id: number;
  short_room_id: number;
  area_id: number;
  area_name: string;
  parent_area_id: number;
  parent_area_name: string;
  live_status: 0 | 1 | 2;
  live_start_time: number;
  online: number;
  title: string;
  cover: string;
  tags: string;
  description: string;
}

export interface Progress {
  count: number;
  total: number;
}

export interface TaskStatus {
  monitor_enabled: boolean;
  recorder_enabled: boolean;
  running_status: RunningStatus;
  stream_url: string;
  stream_host: string;
  dl_total: number;
  dl_rate: number;
  rec_elapsed: number;
  rec_total: number;
  rec_rate: number;
  danmu_total: number;
  danmu_rate: number;
  real_stream_format: StreamFormat | null;
  real_quality_number: QualityNumber | null;
  is_transcoded?: boolean;
  recording_path: string | null;
  postprocessor_status: PostprocessorStatus;
  postprocessing_path: string | null;
  postprocessing_progress: Progress | null;
  skipping_current_live?: boolean;
  skipped_live_start_time?: number | null;
  skip_auto_resume_on_title_change?: boolean;
  title_filtered?: boolean;
  matched_title_filter?: string | null;
}

export interface RoomCustomOptionsValues {
  out_dir: string | null;
  remux_to_mp4: boolean | null;
}

export interface RoomEffectiveOptionsValues {
  out_dir: string;
  remux_to_mp4: boolean;
}

export interface RoomCustomOptionsResponse {
  room_id: number;
  overrides: RoomCustomOptionsValues;
  effective: RoomEffectiveOptionsValues;
  global_defaults: RoomEffectiveOptionsValues;
}

export interface RemuxScanItem {
  path: string;
  name: string;
  dir: string;
  size: number;
  mtime: number;
  ext: string;
  has_mp4: boolean;
}

export interface RemuxScanResponse {
  dir: string;
  recursive: boolean;
  total: number;
  truncated: boolean;
  items: RemuxScanItem[];
}

export type ManualRemuxStatus = 'queued' | 'running' | 'completed' | 'failed';

export interface ManualRemuxJob {
  job_id: string;
  source_path: string;
  output_path: string;
  status: ManualRemuxStatus;
  progress: number;
  delete_source: boolean;
  overwrite: boolean;
  error: string;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
}

export interface ManualRemuxJobsResponse {
  items: ManualRemuxJob[];
}

export interface MergeScanItem {
  path: string;
  name: string;
  dir: string;
  size: number;
  mtime: number;
  ext: string;
  has_xml: boolean;
  xml_path: string | null;
}

export interface MergeScanResponse {
  dir: string;
  recursive: boolean;
  total: number;
  truncated: boolean;
  items: MergeScanItem[];
}

export interface MergeSegmentProbe {
  path: string;
  name: string;
  duration_sec: number;
  video_codec: string;
  width: number | null;
  height: number | null;
  pix_fmt: string;
  fps: number | null;
  video_duration_sec: number | null;
  audio_codec: string;
  sample_rate: number | null;
  channels: number | null;
  audio_duration_sec: number | null;
  av_drift_sec: number;
  size: number;
  ext: string;
  has_xml: boolean;
  xml_path: string | null;
}

export interface MergeProbeResponse {
  compatible: boolean;
  errors: string[];
  warnings: string[];
  segments: MergeSegmentProbe[];
  total_duration_sec: number;
  total_size: number;
  required_bytes: number;
  disk_free_bytes: number | null;
  xml_count: number;
  suggested_output_path: string;
  suggested_xml_path: string;
  output_ext: string;
}

export type ManualMergeStatus = 'queued' | 'running' | 'completed' | 'failed';

export interface ManualMergeDanmakuCounts {
  d: number;
  sc: number;
  gift: number;
  guard: number;
  toast: number;
  total: number;
}

export interface ManualMergeJob {
  job_id: string;
  source_paths: string[];
  output_path: string;
  output_xml_path: string | null;
  merge_danmaku: boolean;
  status: ManualMergeStatus;
  progress: number;
  total_duration_sec: number;
  warnings: string[];
  danmaku_counts: ManualMergeDanmakuCounts | null;
  error: string;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
}

export interface ManualMergeJobsResponse {
  items: ManualMergeJob[];
}

export interface SkipCurrentLiveData {
  room_id: number;
  skipping_current_live: boolean;
  skipped_live_start_time: number | null;
  recorder_enabled: boolean;
  delete_files?: boolean;
  kept_files?: boolean;
  deleted_files?: string[];
  failed_deletes?: string[];
  internal_danmaku_active?: boolean;
  resumed_recording?: boolean;
}

export interface TaskData {
  user_info: UserInfo;
  room_info: RoomInfo;
  task_status: TaskStatus;
}

export interface TaskParam {
  out_dir: string;
  path_template: string;
  filesize_limit: number;
  duration_limit: number;
  convert_filename_to_tw?: boolean;
  base_api_urls: string[];
  base_live_api_urls: string[];
  base_play_info_api_urls: string[];
  user_agent: string;
  cookie: string;
  danmu_uname: boolean;
  record_gift_send: boolean;
  record_free_gifts: boolean;
  record_guard_buy: boolean;
  record_super_chat: boolean;
  save_raw_danmaku: boolean;
  stream_format: StreamFormat;
  recording_mode: RecordingMode;
  quality_number: QualityNumber;
  fmp4_stream_timeout: number;
  read_timeout: number;
  disconnection_timeout: number | null;
  buffer_size: number;
  save_cover: boolean;
  cover_save_strategy: CoverSaveStrategy;
  cover_widescreen?: boolean;
  remux_to_mp4: boolean;
  inject_extra_metadata: boolean;
  delete_source: DeleteStrategy;
  title_filter_patterns?: string;
  prefer_origin_stream?: boolean;
  hevc_strategy?: HevcStrategy;
}

export interface StreamProfileStream {
  index?: number;
  codec_name?: string;
  codec_long_name?: string;
  profile?: string;
  codec_type?: 'video' | 'audio' | string;
  width?: number;
  height?: number;
  pix_fmt?: string;
  r_frame_rate?: string;
  avg_frame_rate?: string;
  bit_rate?: string;
  sample_rate?: string;
  channels?: number;
  channel_layout?: string;
  [key: string]: unknown;
}

export interface StreamProfile {
  streams?: StreamProfileStream[];
  format?: {
    format_name?: string;
    format_long_name?: string;
    nb_streams?: number;
    probe_score?: number;
    tags?: Record<string, string | undefined>;
    [key: string]: unknown;
  };
}

export interface VideoFileDetail {
  path: string;
  size: number;
  status: 'recording' | 'remuxing' | 'injecting' | 'completed' | 'missing' | 'unknown';
}

export interface DanmakuFileDetail {
  path: string;
  size: number;
  status: 'recording' | 'completed' | 'missing' | 'unknown';
}

export interface LogFileInfo {
  name: string;
  size: number;
  mtime: string;
}

export interface LogFilesResponse {
  log_dir: string;
  files: LogFileInfo[];
}

export interface LogEntry {
  ts: string;
  level: string;
  source: string;
  room_id: string;
  text: string;
  raw: string;
}

export interface LogTailResponse {
  file: string;
  size: number;
  mtime: string;
  total_returned: number;
  entries: LogEntry[];
  cross_file?: boolean;
  files_scanned?: number;
  matched_files?: string[];
}

export interface LogAlertsResponse {
  total_returned: number;
  entries: LogEntry[];
}

export interface PostprocessFailedItem {
  id: string;
  room_id: number;
  source_path: string;
  status: string;
  result_path: string | null;
  error: string;
  attempts: number;
  created_at: number;
  updated_at: number;
  started_at: number | null;
  finished_at: number | null;
}

export interface PostprocessRetrySkippedItem {
  id: string;
  room_id: number;
  source_path: string;
  reason: string;
}

export interface PostprocessRetryAllData {
  requeued: PostprocessFailedItem[];
  skipped: PostprocessRetrySkippedItem[];
}

export type CookieLoginStatus = 'unknown' | 'valid' | 'invalid' | 'error';

export interface CookieStatus {
  has_cookie: boolean;
  expiry_ts: number | null;
  expiry_at: string | null;
  remaining_days: number | null;
  login_status: CookieLoginStatus;
  last_checked_at: string | null;
}

/* ---------- Settings (camelCase JSON per Pydantic alias_generator) ---------- */

export type Nullable<T> = { [K in keyof T]?: T[K] | null };

export interface OutputSettings {
  outDir: string;
  pathTemplate: string;
  filesizeLimit: number;
  durationLimit: number;
  convertFilenameToTw?: boolean;
  mpvPath?: string;
}

export type OutputOptions = Nullable<Omit<OutputSettings, 'mpvPath'>>;

export interface LoggingSettings {
  logDir: string;
  consoleLogLevel: LogLevel;
  backupCount: number;
}

export interface BiliApiSettings {
  baseApiUrls: string[];
  baseLiveApiUrls: string[];
  basePlayInfoApiUrls: string[];
}

export interface HeaderSettings {
  userAgent: string;
  cookie: string;
}

export type HeaderOptions = Nullable<HeaderSettings>;

export interface DanmakuSettings {
  danmuUname: boolean;
  recordGiftSend: boolean;
  recordFreeGifts: boolean;
  recordGuardBuy: boolean;
  recordSuperChat: boolean;
  saveRawDanmaku: boolean;
}

export type DanmakuOptions = Nullable<DanmakuSettings>;

export interface RecorderSettings {
  streamFormat: StreamFormat;
  recordingMode: RecordingMode;
  qualityNumber: QualityNumber;
  fmp4StreamTimeout: number;
  readTimeout: number;
  disconnectionTimeout: number;
  bufferSize: number;
  saveCover: boolean;
  coverSaveStrategy: CoverSaveStrategy;
  coverWidescreen?: boolean;
  titleFilterPatterns: string;
  preferOriginStream?: boolean;
  hevcStrategy?: HevcStrategy;
}

export type RecorderOptions = Nullable<RecorderSettings>;

export interface PostprocessingSettings {
  remuxToMp4: boolean;
  injectExtraMetadata: boolean;
  deleteSource: DeleteStrategy;
}

export type PostprocessingOptions = Nullable<PostprocessingSettings>;

export interface SpaceSettings {
  checkInterval: number;
  spaceThreshold: number;
  recycleRecords: boolean;
  overflowDir: string;
  overflowReserve: number;
  overflowFallbackDelete: boolean;
  earlyRemuxHeadroom: boolean;
}

export interface MessageTemplateFields {
  beganMessageType: string;
  beganMessageTitle: string;
  beganMessageContent: string;
  endedMessageType: string;
  endedMessageTitle: string;
  endedMessageContent: string;
  spaceMessageType: string;
  spaceMessageTitle: string;
  spaceMessageContent: string;
  errorMessageType: string;
  errorMessageTitle: string;
  errorMessageContent: string;
}

export interface NotificationCommonFields extends MessageTemplateFields {
  enabled: boolean;
  notifyBegan: boolean;
  notifyEnded: boolean;
  notifyError: boolean;
  notifySpace: boolean;
}

export interface EmailNotificationSettings extends NotificationCommonFields {
  srcAddr: string;
  dstAddr: string;
  authCode: string;
  smtpHost: string;
  smtpPort: number;
}

export interface ServerchanNotificationSettings extends NotificationCommonFields {
  sendkey: string;
}

export interface PushdeerNotificationSettings extends NotificationCommonFields {
  server: string;
  pushkey: string;
}

export interface PushplusNotificationSettings extends NotificationCommonFields {
  token: string;
  topic: string;
}

export interface TelegramNotificationSettings extends NotificationCommonFields {
  token: string;
  chatid: string;
  server: string;
}

export interface BarkNotificationSettings extends NotificationCommonFields {
  server: string;
  pushkey: string;
}

export interface WebhookEventSettings {
  liveBegan: boolean;
  liveEnded: boolean;
  roomChange: boolean;
  recordingStarted: boolean;
  recordingFinished: boolean;
  recordingCancelled: boolean;
  videoFileCreated: boolean;
  videoFileCompleted: boolean;
  danmakuFileCreated: boolean;
  danmakuFileCompleted: boolean;
  rawDanmakuFileCreated: boolean;
  rawDanmakuFileCompleted: boolean;
  coverImageDownloaded: boolean;
  videoPostprocessingCompleted: boolean;
  postprocessingCompleted: boolean;
  spaceNoEnough: boolean;
  errorOccurred: boolean;
}

export interface WebhookSettings extends WebhookEventSettings {
  url: string;
}

export interface TaskOptions {
  output: OutputOptions;
  header: HeaderOptions;
  danmaku: DanmakuOptions;
  recorder: RecorderOptions;
  postprocessing: PostprocessingOptions;
}

export interface Settings {
  version: string;
  output: OutputSettings;
  logging: LoggingSettings;
  biliApi: BiliApiSettings;
  header: HeaderSettings;
  danmaku: DanmakuSettings;
  recorder: RecorderSettings;
  postprocessing: PostprocessingSettings;
  space: SpaceSettings;
  emailNotification: EmailNotificationSettings;
  serverchanNotification: ServerchanNotificationSettings;
  pushdeerNotification: PushdeerNotificationSettings;
  pushplusNotification: PushplusNotificationSettings;
  telegramNotification: TelegramNotificationSettings;
  barkNotification: BarkNotificationSettings;
  webhooks: WebhookSettings[];
}

/* ---------- History & Rate Metrics ---------- */

export type HistorySessionStatus =
  | 'recording'
  | 'finished'
  | 'cancelled'
  | 'interrupted'
  | 'danmaku_only';

export type HistoryPostprocessStatus =
  | 'none'
  | 'pending'
  | 'processing'
  | 'completed'
  | 'partial_failed'
  | 'failed'
  | 'skipped';

export interface HistoryTitleChange {
  ts: number;
  title: string;
}

export interface HistorySession {
  id: number;
  room_id: number;
  user_name: string;
  title: string;
  area_name: string;
  started_at: number;
  ended_at: number | null;
  last_heartbeat_at: number;
  duration_sec: number;
  total_size: number;
  status: HistorySessionStatus;
  is_interrupted: boolean;
  interrupted_reason: string;
  postprocess_status: HistoryPostprocessStatus;
  postprocess_summary: string;
  file_count: number;
  avg_dl_rate: number;
  avg_rec_rate: number;
  peak_dl_rate: number;
  peak_rec_rate: number;
  reconnect_count?: number;
  stall_restart_count?: number;
  lost_segments?: number;
  lost_duration_sec?: number;
  health_status?: 'healthy' | 'warning' | 'error';
  health_summary?: string;
  title_history?: HistoryTitleChange[];
  quality_number?: QualityNumber | null;
  is_transcoded?: boolean;
  stream_format?: string;
  total_revenue_yuan?: number | null;
  gift_revenue_yuan?: number | null;
  sc_revenue_yuan?: number | null;
  guard_revenue_yuan?: number | null;
  guard_governor_count?: number;
  guard_admiral_count?: number;
  guard_captain_count?: number;
  guard_governor_revenue_yuan?: number | null;
  guard_admiral_revenue_yuan?: number | null;
  guard_captain_revenue_yuan?: number | null;
  guard_months?: number;
  guard_has_annual?: boolean;
  guard_governor_months?: number;
  guard_admiral_months?: number;
  guard_captain_months?: number;
  guard_governor_has_annual?: boolean;
  guard_admiral_has_annual?: boolean;
  guard_captain_has_annual?: boolean;
  guard_governor_annual_count?: number;
  guard_admiral_annual_count?: number;
  guard_captain_annual_count?: number;
  was_resumed_from_skip?: boolean;
}

export interface HistorySessionSummary {
  total_sessions: number;
  interrupted_count: number;
  finished_count: number;
  cancelled_count: number;
  recording_count: number;
  danmaku_only_count?: number;
  total_bytes: number;
  total_revenue_yuan?: number;
  gift_revenue_yuan?: number;
  sc_revenue_yuan?: number;
  guard_revenue_yuan?: number;
  guard_governor_count?: number;
  guard_admiral_count?: number;
  guard_captain_count?: number;
  guard_governor_revenue_yuan?: number;
  guard_admiral_revenue_yuan?: number;
  guard_captain_revenue_yuan?: number;
  guard_months?: number;
  guard_has_annual?: boolean;
  guard_governor_months?: number;
  guard_admiral_months?: number;
  guard_captain_months?: number;
  guard_governor_has_annual?: boolean;
  guard_admiral_has_annual?: boolean;
  guard_captain_has_annual?: boolean;
  guard_governor_annual_count?: number;
  guard_admiral_annual_count?: number;
  guard_captain_annual_count?: number;
  revenue_session_count?: number;
}

export interface HistoryRoomOption {
  room_id: number;
  user_name: string;
}

export interface HistorySessionsResponse {
  items: HistorySession[];
  total: number;
  limit: number;
  offset: number;
  summary: HistorySessionSummary;
  rooms: HistoryRoomOption[];
}

export interface HistorySessionFile {
  id: number;
  session_id: number;
  room_id: number;
  source_key: string;
  source_path: string;
  result_path: string;
  file_size: number;
  postprocess_status: HistoryPostprocessStatus;
  postprocess_error: string;
  updated_at: number;
}

export interface RateMetricPoint {
  ts: number;
  resolution: number;
  dl_rate: number;
  rec_rate: number;
  max_dl_rate: number;
  max_rec_rate: number;
  sample_count: number;
}

export interface HistorySessionDetail extends HistorySession {
  files: HistorySessionFile[];
  metrics: RateMetricPoint[];
}

export interface StreamerHistorySummary {
  total_sessions: number;
  finished_count: number;
  interrupted_count: number;
  cancelled_count: number;
  recording_count: number;
  danmaku_only_count?: number;
  total_duration_sec: number;
  total_bytes: number;
  total_danmu: number;
  avg_interacting_users: number | null;
  total_unique_interacting_users: number | null;
  sessions_with_danmaku_xml: number;
  active_days_365: number;
  total_revenue_yuan?: number;
  gift_revenue_yuan?: number;
  sc_revenue_yuan?: number;
  guard_revenue_yuan?: number;
  guard_count?: number;
  guard_governor_count?: number;
  guard_admiral_count?: number;
  guard_captain_count?: number;
  guard_governor_revenue_yuan?: number;
  guard_admiral_revenue_yuan?: number;
  guard_captain_revenue_yuan?: number;
  guard_months?: number;
  guard_has_annual?: boolean;
  guard_governor_months?: number;
  guard_admiral_months?: number;
  guard_captain_months?: number;
  guard_governor_has_annual?: boolean;
  guard_admiral_has_annual?: boolean;
  guard_captain_has_annual?: boolean;
  guard_governor_annual_count?: number;
  guard_admiral_annual_count?: number;
  guard_captain_annual_count?: number;
  revenue_session_count?: number;
  offline_revenue_yuan?: number;
  offline_event_count?: number;
  offline_guard_count?: number;
  offline_guard_revenue_yuan?: number;
  offline_sc_revenue_yuan?: number;
  offline_gift_revenue_yuan?: number;
}

export interface OfflineRevenueEvent {
  id: number;
  event_ts: number;
  kind: 'guard' | 'sc' | 'gift';
  uid: string;
  sender_name: string;
  title: string;
  guard_level: number;
  guard_months: number;
  count: number;
  revenue_yuan: number;
}

export interface StreamerCalendarDay {
  date: string;
  session_count: number;
  duration_sec: number;
  danmu_count: number;
  danmaku_only_count?: number;
  danmaku_only_duration_sec?: number;
  level: number;
}

export interface StreamerHistorySession extends HistorySession {
  interacting_users: number | null;
  danmaku_xml_count: number;
  danmu_count?: number;
  sc_count?: number;
  guard_count?: number;
  gift_count?: number;
}

export interface StreamerHistoryResponse {
  room_id: number;
  user_name: string;
  uid: number;
  face: string;
  area_name: string;
  parent_area_name: string;
  live_status: number;
  summary: StreamerHistorySummary;
  calendar: StreamerCalendarDay[];
  sessions: StreamerHistorySession[];
  offline_revenue_events?: OfflineRevenueEvent[];
  total: number;
  limit: number;
  offset: number;
}

export type StreamerAudienceMessageKind = 'd' | 'sc' | 'guard' | 'gift';

export interface StreamerAudienceMatchedUser {
  uid: string;
  user: string;
  total_messages: number;
  session_count: number;
}

export interface StreamerAudienceMessage {
  kind: StreamerAudienceMessageKind;
  time_sec: number;
  uid: string;
  user: string;
  text: string;
  extra: string;
}

export interface StreamerAudienceSession {
  session_id: number;
  title: string;
  started_at: number;
  ended_at: number | null;
  duration_sec: number;
  status?: string;
  message_count: number;
  messages: StreamerAudienceMessage[];
}

export interface StreamerAudienceSearchResponse {
  room_id: number;
  query: string;
  matched_users: StreamerAudienceMatchedUser[];
  total_messages: number;
  matched_session_count: number;
  scanned_session_count: number;
  sessions: StreamerAudienceSession[];
}

/* ---------- Inspector (Dual-file comparison & packet timeline check) ---------- */

export type InspectorHealth = 'clean' | 'minor' | 'damaged';

export interface InspectorAnomalyEvent {
  at_sec: number;
  at_hms: string;
  track: string;
  kind: string;
  duration_sec: number;
  detail: string;
}

export interface InspectorFileReport {
  path: string;
  filename: string;
  file_size: number;
  readable: boolean;
  error: string;
  duration_sec: number;
  video_duration_sec: number | null;
  audio_duration_sec: number | null;
  av_diff_sec: number;
  width: number;
  height: number;
  fps: number;
  video_codec: string;
  audio_codec: string;
  overall_bitrate_bps?: number;
  video_bitrate_bps?: number;
  audio_bitrate_bps?: number;
  gap_count: number;
  total_gap_sec: number;
  discontinuity_count?: number;
  backward_jump_count: number;
  dropout_sec_count: number;
  decode_error_count: number;
  anomalies: InspectorAnomalyEvent[];
  health: InspectorHealth;
}

export interface InspectorSideSummary {
  label: string;
  paths: string[];
  files: InspectorFileReport[];
  segment_count: number;
  all_readable: boolean;
  total_size: number;
  total_duration_sec: number;
  avg_bitrate_bps?: number;
  avg_video_bitrate_bps?: number;
  gap_count: number;
  total_gap_sec: number;
  discontinuity_count?: number;
  backward_jump_count: number;
  dropout_sec_count: number;
  max_av_diff_sec: number;
  decode_error_count: number;
  health: InspectorHealth;
  anomalies: InspectorAnomalyEvent[];
}

export interface InspectorCompareResult {
  winner: 'left' | 'right' | 'tie';
  winner_label: string;
  reason: string;
  duration_diff_sec: number;
  bitrate_diff_bps?: number;
  bitrate_ratio?: number;
  left: InspectorSideSummary;
  right: InspectorSideSummary;
}

export type InspectorEndReason =
  | 'streamer_ended'
  | 'recorder_stopped'
  | 'recorder_interrupted'
  | 'recording'
  | 'unknown';

export interface InspectorReferenceBroadcast {
  start_ts: number;
  end_ts: number | null;
  duration_sec: number | null;
  start_source: 'official' | 'recorded';
  status: string;
  end_reason?: InspectorEndReason;
  had_recorder_stop?: boolean;
  has_midstream_break?: boolean;
  title?: string;
}

export interface InspectorPairedSession {
  pair_id: string;
  room_id: number | null;
  streamer_hint: string;
  start_ts: number;
  start_diff_sec: number;
  left_paths: string[];
  right_paths: string[];
  left_size: number;
  right_size: number;
  live_start_time?: number | null;
  reference_broadcast?: InspectorReferenceBroadcast | null;
}

export interface InspectorScanPairsResponse {
  left_dir: string;
  right_dir: string;
  pairs: InspectorPairedSession[];
  total_pairs: number;
  unpaired_left: number;
  unpaired_right: number;
}

export interface InspectorRecycleResponse {
  recycled: string[];
  skipped: Array<{ path: string; reason: string }>;
  message: string;
}

export interface InspectorMpvPreviewResponse {
  launched: boolean;
  mpv_path: string;
  chapters_count: number;
  message: string;
}

export interface RateMetricStats {
  avg_dl_rate: number;
  peak_dl_rate: number;
  avg_rec_rate: number;
  peak_rec_rate: number;
  sample_count: number;
}

export interface HistoryMetricsResponse {
  room_id: number;
  session_id: number | null;
  start_ts: number;
  end_ts: number;
  points: RateMetricPoint[];
  stats: RateMetricStats;
}

export interface LiveEventMessage {
  type: string;
  data: Record<string, unknown>;
}

/* ---------- Remote Update ---------- */

export interface UpdateLastResult {
  status: 'applied' | 'rolled_back' | 'failed';
  from_version?: string | null;
  to_version?: string | null;
  timestamp?: number | string | null;
  message?: string | null;
}

export interface UpdateSettingsData {
  auto_check: boolean;
  check_interval_hours: number;
  auto_update_on_idle: boolean;
}

export interface UpdateStatus {
  current_version: string;
  repo: string;
  can_apply: boolean;
  watchdog_note: string;
  state: 'idle' | 'checking' | 'downloading' | 'scheduled' | 'applying' | 'error';
  checking: boolean;
  last_checked_at: number | null;
  check_error: string | null;
  update_available: boolean;
  latest_version: string | null;
  release_name: string | null;
  release_notes: string | null;
  release_url: string | null;
  published_at: string | null;
  asset_name: string | null;
  asset_size: number | null;
  compatible: boolean;
  incompatibility_reason: string | null;
  all_idle: boolean;
  busy_reason: string;
  scheduled: boolean;
  scheduled_version: string | null;
  scheduled_at: number | null;
  progress_percent: number;
  error_message: string | null;
  last_result: UpdateLastResult | null;
  settings: UpdateSettingsData;
}
