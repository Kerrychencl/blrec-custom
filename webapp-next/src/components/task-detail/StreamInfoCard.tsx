import {
  formatBytes,
  formatDuration,
  formatQuality,
  formatQualityLabel,
  formatStreamFormat,
} from '../../lib/format';
import type { QualityNumber, StreamFormat, StreamProfile, TaskParam } from '../../types/api';

export function formatFps(raw?: string): string {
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

interface StreamInfoCardProps {
  profile: StreamProfile;
  metadata: Record<string, unknown>;
  streamFormat?: StreamFormat | null;
  qualityNumber?: QualityNumber | null;
  isTranscoded?: boolean;
}

export function StreamInfoCard({
  profile,
  metadata,
  streamFormat,
  qualityNumber,
  isTranscoded,
}: StreamInfoCardProps) {
  const videoStream = profile.streams?.find((s) => s.codec_type === 'video');
  const audioStream = profile.streams?.find((s) => s.codec_type === 'audio');
  const metadataEntries = Object.entries(metadata).filter(([k]) => k !== 'keyframes');

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <section
        className="space-y-3 rounded-xl border p-4"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold">串流分析規格 (Stream Profile)</h2>
          {(streamFormat || qualityNumber) && (
            <div className="flex items-center gap-1.5 text-xs">
              {streamFormat && (
                <span
                  className="font-mono-num rounded px-1.5 py-0.5 font-medium"
                  style={{ background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }}
                >
                  {formatStreamFormat(streamFormat)}
                </span>
              )}
              {qualityNumber && (
                <span
                  className="rounded px-1.5 py-0.5 font-semibold"
                  style={
                    isTranscoded
                      ? { background: 'var(--warn-soft)', color: 'var(--warn)' }
                      : { background: 'var(--bg-subtle)', color: 'var(--text-primary)' }
                  }
                  title={isTranscoded ? 'Bilibili 二壓轉碼串流' : undefined}
                >
                  {formatQualityLabel(qualityNumber, isTranscoded)}
                </span>
              )}
            </div>
          )}
        </div>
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
                <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2 sm:gap-x-4 sm:gap-y-1.5">
                  <div>
                    <dt style={{ color: 'var(--text-muted)' }}>編碼</dt>
                    <dd className="font-mono-num m-0 break-all font-medium sm:truncate">
                      {videoStream.codec_name || '—'} {videoStream.profile ? `(${videoStream.profile})` : ''}
                    </dd>
                  </div>
                  <div>
                    <dt style={{ color: 'var(--text-muted)' }}>解析度</dt>
                    <dd className="font-mono-num m-0 break-all font-medium sm:truncate">
                      {videoStream.width && videoStream.height
                        ? `${videoStream.width} × ${videoStream.height}`
                        : '—'}
                    </dd>
                  </div>
                  <div>
                    <dt style={{ color: 'var(--text-muted)' }}>影格率</dt>
                    <dd className="font-mono-num m-0 break-all font-medium sm:truncate">
                      {formatFps(videoStream.avg_frame_rate || videoStream.r_frame_rate)}
                    </dd>
                  </div>
                  <div>
                    <dt style={{ color: 'var(--text-muted)' }}>像素格式</dt>
                    <dd className="font-mono-num m-0 break-all font-medium sm:truncate">{videoStream.pix_fmt || '—'}</dd>
                  </div>
                </dl>
              </div>
            )}

            {audioStream && (
              <div className="rounded-lg p-3" style={{ background: 'var(--bg-subtle)' }}>
                <div className="mb-1.5 font-semibold" style={{ color: 'var(--ok)' }}>
                  音訊軌
                </div>
                <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2 sm:gap-x-4 sm:gap-y-1.5">
                  <div>
                    <dt style={{ color: 'var(--text-muted)' }}>編碼</dt>
                    <dd className="font-mono-num m-0 break-all font-medium sm:truncate">
                      {audioStream.codec_name || '—'} {audioStream.profile ? `(${audioStream.profile})` : ''}
                    </dd>
                  </div>
                  <div>
                    <dt style={{ color: 'var(--text-muted)' }}>取樣率 / 聲道</dt>
                    <dd className="font-mono-num m-0 break-all font-medium sm:truncate">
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
          <dl className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
            {metadataEntries.map(([k, v]) => (
              <div
                key={k}
                className="rounded-md px-2.5 py-1.5"
                style={{ background: 'var(--bg-subtle)' }}
              >
                <dt className="truncate text-xs" style={{ color: 'var(--text-muted)' }}>
                  {k}
                </dt>
                <dd className="font-mono-num m-0 break-all font-medium sm:truncate" title={String(v)}>
                  {typeof v === 'object' ? JSON.stringify(v) : String(v)}
                </dd>
              </div>
            ))}
          </dl>
        )}
      </section>
    </div>
  );
}

interface EffectiveParamCardProps {
  param: TaskParam;
  onEditOverrides: () => void;
}

export function EffectiveParamCard({ param, onEditOverrides }: EffectiveParamCardProps) {
  return (
    <section
      className="rounded-xl border p-4"
      style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
    >
      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <h2 className="text-sm font-semibold">目前生效參數（已合併全域與單房覆寫）</h2>
        <button
          type="button"
          onClick={onEditOverrides}
          className="min-h-[36px] self-start text-xs font-medium underline sm:min-h-0 sm:self-auto"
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
          [
            '儲存封面',
            param.save_cover
              ? `啟用（${param.cover_save_strategy}${param.cover_widescreen === false ? ' · 原始比例' : ' · 自動 16:9'}）`
              : '停用',
          ],
          ['轉封裝 MP4 / 中繼資料', `${param.remux_to_mp4 ? '啟用' : '停用'} / ${param.inject_extra_metadata ? '啟用' : '停用'}`],
          ['來源檔刪除策略', param.delete_source],
          ['彈幕記錄', `禮物:${param.record_gift_send ? '開' : '關'} / 上艦:${param.record_guard_buy ? '開' : '關'} / SC:${param.record_super_chat ? '開' : '關'}`],
          [
            '標題不錄製規則',
            param.title_filter_patterns?.trim() ? param.title_filter_patterns : '未設定',
          ],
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
            <dd className="font-mono-num m-0 mt-0.5 whitespace-pre-wrap break-all font-medium">{val}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
