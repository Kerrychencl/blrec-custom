import type {
  CoverSaveStrategy,
  DeleteStrategy,
  HevcStrategy,
  LogLevel,
  QualityNumber,
  RecordingMode,
  StreamFormat,
  WebhookEventSettings,
} from '../types/api';

export const PATH_TEMPLATE_PATTERN =
  /^(?:[^\\/:*?"<>|\t\n\r\f\v{}]*?\{(?:roomid|uname|title|area|parent_area|year|month|day|hour|minute|second)\}[^\\/:*?"<>|\t\n\r\f\v{}]*?)+?(?:\/(?:[^\\/:*?"<>|\t\n\r\f\v{}]*?\{(?:roomid|uname|title|area|parent_area|year|month|day|hour|minute|second)\}[^\\/:*?"<>|\t\n\r\f\v{}]*?)+?)*$/;

export const PATH_TEMPLATE_DEFAULT =
  '{roomid} - {uname}/blive_{roomid}_{year}-{month}-{day}-{hour}{minute}{second}';

export const PATH_TEMPLATE_VARIABLES = [
  { name: 'roomid', desc: '房間號' },
  { name: 'uname', desc: '主播名稱' },
  { name: 'title', desc: '直播間標題' },
  { name: 'area', desc: '子分區名稱' },
  { name: 'parent_area', desc: '主分區名稱' },
  { name: 'year', desc: '建立年份' },
  { name: 'month', desc: '建立月份' },
  { name: 'day', desc: '建立日期' },
  { name: 'hour', desc: '建立小時' },
  { name: 'minute', desc: '建立分鐘' },
  { name: 'second', desc: '建立秒數' },
] as const;

export const QUALITY_LABEL: Record<QualityNumber, string> = {
  30000: '杜比',
  25000: '原畫真彩',
  20000: '4K',
  10000: '原畫',
  401: '藍光 (杜比)',
  400: '藍光',
  250: '超清',
  150: '高清',
  80: '流暢',
};

export const QUALITY_OPTIONS: ReadonlyArray<{ label: string; value: QualityNumber }> = [
  { label: '杜比 (30000)', value: 30000 },
  { label: '原畫真彩 (25000)', value: 25000 },
  { label: '4K (20000)', value: 20000 },
  { label: '原畫 (10000)', value: 10000 },
  { label: '藍光・杜比 (401)', value: 401 },
  { label: '藍光 (400)', value: 400 },
  { label: '超清 (250)', value: 250 },
  { label: '高清 (150)', value: 150 },
  { label: '流暢 (80)', value: 80 },
];

export const STREAM_FORMAT_OPTIONS: ReadonlyArray<{ label: string; value: StreamFormat }> = [
  { label: 'FLV', value: 'flv' },
  { label: 'HLS (fMP4)', value: 'fmp4' },
];

export const STREAM_FORMAT_LABEL: Record<StreamFormat, string> = {
  flv: 'FLV',
  fmp4: 'fMP4',
  ts: 'TS',
};

export const RECORDING_MODE_OPTIONS: ReadonlyArray<{ label: string; value: RecordingMode }> = [
  { label: '標準模式', value: 'standard' },
  { label: '原始模式', value: 'raw' },
];

export const HEVC_STRATEGY_OPTIONS: ReadonlyArray<{ label: string; value: HevcStrategy }> = [
  { label: '關閉（維持 H.264）', value: 'off' },
  { label: '僅二壓時切 H.265', value: 'on_bluray' },
  { label: '優先使用 H.265（省硬碟）', value: 'always' },
];

export const TIMEOUT_OPTIONS = [
  { label: '3 秒', value: 3 },
  { label: '5 秒', value: 5 },
  { label: '10 秒', value: 10 },
  { label: '30 秒', value: 30 },
  { label: '1 分鐘', value: 60 },
  { label: '3 分鐘', value: 180 },
  { label: '5 分鐘', value: 300 },
  { label: '10 分鐘', value: 600 },
] as const;

export const DISCONNECTION_TIMEOUT_OPTIONS = [
  { label: '3 分鐘', value: 180 },
  { label: '5 分鐘', value: 300 },
  { label: '10 分鐘', value: 600 },
  { label: '15 分鐘', value: 900 },
  { label: '20 分鐘', value: 1200 },
  { label: '30 分鐘', value: 1800 },
] as const;

export const BUFFER_OPTIONS = [
  { label: '4 KB', value: 1024 * 4 },
  { label: '8 KB', value: 1024 * 8 },
  { label: '16 KB', value: 1024 * 16 },
  { label: '32 KB', value: 1024 * 32 },
  { label: '64 KB', value: 1024 * 64 },
  { label: '128 KB', value: 1024 * 128 },
  { label: '256 KB', value: 1024 * 256 },
  { label: '512 KB', value: 1024 * 512 },
  { label: '1 MB', value: 1024 ** 2 },
  { label: '2 MB', value: 1024 ** 2 * 2 },
  { label: '4 MB', value: 1024 ** 2 * 4 },
  { label: '8 MB', value: 1024 ** 2 * 8 },
  { label: '16 MB', value: 1024 ** 2 * 16 },
  { label: '32 MB', value: 1024 ** 2 * 32 },
  { label: '64 MB', value: 1024 ** 2 * 64 },
  { label: '128 MB', value: 1024 ** 2 * 128 },
  { label: '256 MB', value: 1024 ** 2 * 256 },
  { label: '512 MB', value: 1024 ** 2 * 512 },
] as const;

export const COVER_SAVE_STRATEGY_OPTIONS: ReadonlyArray<{ label: string; value: CoverSaveStrategy }> = [
  { label: '預設（每段錄製儲存）', value: 'default' },
  { label: '去重（同封面僅存一次）', value: 'dedup' },
];

export const DELETE_STRATEGY_OPTIONS: ReadonlyArray<{ label: string; value: DeleteStrategy }> = [
  { label: '自動（轉封裝成功後刪除）', value: 'auto' },
  { label: '謹慎（無警告且成功才刪除）', value: 'safe' },
  { label: '永不刪除', value: 'never' },
];

export const SPACE_CHECK_INTERVAL_OPTIONS = [
  { label: '停用檢查', value: 0 },
  { label: '10 秒', value: 10 },
  { label: '30 秒', value: 30 },
  { label: '1 分鐘', value: 60 },
  { label: '3 分鐘', value: 180 },
  { label: '5 分鐘', value: 300 },
  { label: '10 分鐘', value: 600 },
] as const;

export const SPACE_THRESHOLD_OPTIONS = [
  { label: '1 GB', value: 1024 ** 3 },
  { label: '3 GB', value: 1024 ** 3 * 3 },
  { label: '5 GB', value: 1024 ** 3 * 5 },
  { label: '10 GB', value: 1024 ** 3 * 10 },
  { label: '20 GB', value: 1024 ** 3 * 20 },
  { label: '30 GB', value: 1024 ** 3 * 30 },
  { label: '50 GB', value: 1024 ** 3 * 50 },
  { label: '100 GB', value: 1024 ** 3 * 100 },
] as const;

export const SPACE_OVERFLOW_RESERVE_OPTIONS = [
  { label: '5 GB', value: 1024 ** 3 * 5 },
  { label: '10 GB', value: 1024 ** 3 * 10 },
  { label: '20 GB（建議）', value: 1024 ** 3 * 20 },
  { label: '30 GB', value: 1024 ** 3 * 30 },
  { label: '50 GB', value: 1024 ** 3 * 50 },
  { label: '100 GB', value: 1024 ** 3 * 100 },
] as const;

export const CONSOLE_LOG_LEVEL_OPTIONS: ReadonlyArray<{ label: string; value: LogLevel }> = [
  { label: 'DEBUG', value: 'DEBUG' },
  { label: 'INFO', value: 'INFO' },
  { label: 'WARNING', value: 'WARNING' },
  { label: 'ERROR', value: 'ERROR' },
  { label: 'CRITICAL', value: 'CRITICAL' },
];

export const WEBHOOK_EVENT_LABELS: ReadonlyArray<{ key: keyof WebhookEventSettings; label: string }> = [
  { key: 'liveBegan', label: '開播' },
  { key: 'liveEnded', label: '下播' },
  { key: 'roomChange', label: '房間資訊變更' },
  { key: 'recordingStarted', label: '開始錄製' },
  { key: 'recordingFinished', label: '錄製完成' },
  { key: 'recordingCancelled', label: '錄製取消' },
  { key: 'videoFileCreated', label: '影片檔建立' },
  { key: 'videoFileCompleted', label: '影片檔完成' },
  { key: 'danmakuFileCreated', label: '彈幕檔建立' },
  { key: 'danmakuFileCompleted', label: '彈幕檔完成' },
  { key: 'rawDanmakuFileCreated', label: '原始彈幕檔建立' },
  { key: 'rawDanmakuFileCompleted', label: '原始彈幕檔完成' },
  { key: 'coverImageDownloaded', label: '封面圖下載完成' },
  { key: 'videoPostprocessingCompleted', label: '單檔後處理完成' },
  { key: 'postprocessingCompleted', label: '整批後處理完成' },
  { key: 'spaceNoEnough', label: '硬碟空間不足' },
  { key: 'errorOccurred', label: '發生異常錯誤' },
];
