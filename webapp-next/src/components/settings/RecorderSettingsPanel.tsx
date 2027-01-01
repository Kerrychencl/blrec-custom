import type { FormEvent } from 'react';
import { Save } from 'lucide-react';
import {
  BUFFER_OPTIONS,
  COVER_SAVE_STRATEGY_OPTIONS,
  DISCONNECTION_TIMEOUT_OPTIONS,
  HEVC_STRATEGY_OPTIONS,
  QUALITY_OPTIONS,
  RECORDING_MODE_OPTIONS,
  STREAM_FORMAT_OPTIONS,
  TIMEOUT_OPTIONS,
} from '../../lib/constants';
import type { HevcStrategy, Settings } from '../../types/api';

const inputStyle = {
  background: 'var(--bg-subtle)',
  borderColor: 'var(--border-strong)',
  color: 'var(--text-primary)',
};

interface RecorderSettingsPanelProps {
  recorder: Settings['recorder'];
  onChange: (next: Settings['recorder']) => void;
  saving: boolean;
  onSave: (recorder: Settings['recorder']) => Promise<void>;
}

export function RecorderSettingsPanel({
  recorder,
  onChange,
  saving,
  onSave,
}: RecorderSettingsPanelProps) {
  return (
    <form
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        void onSave(recorder);
      }}
      className="space-y-4"
    >
      <div className="space-y-2.5">
        <div
          className="flex flex-col gap-2 rounded-lg border px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <label htmlFor="set-stream-fmt" className="text-sm font-medium">
            預設串流格式
          </label>
          <select
            id="set-stream-fmt"
            value={recorder.streamFormat}
            onChange={(e) =>
              onChange({
                ...recorder,
                streamFormat: e.target.value as Settings['recorder']['streamFormat'],
              })
            }
            className="min-h-10 w-full rounded-md border px-3 py-1.5 text-sm sm:min-h-0 sm:w-64"
            style={inputStyle}
          >
            {STREAM_FORMAT_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div
          className="flex flex-col gap-2 rounded-lg border px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <label htmlFor="set-rec-mode" className="text-sm font-medium">
            錄製模式
          </label>
          <select
            id="set-rec-mode"
            value={recorder.recordingMode}
            onChange={(e) =>
              onChange({
                ...recorder,
                recordingMode: e.target.value as Settings['recorder']['recordingMode'],
              })
            }
            className="min-h-10 w-full rounded-md border px-3 py-1.5 text-sm sm:min-h-0 sm:w-64"
            style={inputStyle}
          >
            {RECORDING_MODE_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div
          className="flex flex-col gap-2 rounded-lg border px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <label htmlFor="set-quality" className="text-sm font-medium">
            優先畫質
          </label>
          <select
            id="set-quality"
            value={recorder.qualityNumber}
            onChange={(e) =>
              onChange({
                ...recorder,
                qualityNumber: Number(e.target.value) as Settings['recorder']['qualityNumber'],
              })
            }
            className="min-h-10 w-full rounded-md border px-3 py-1.5 text-sm sm:min-h-0 sm:w-64"
            style={inputStyle}
          >
            {QUALITY_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div
          className="flex flex-col gap-2 rounded-lg border px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <label htmlFor="set-fmp4-to" className="text-sm font-medium">
            fMP4 串流逾時
          </label>
          <select
            id="set-fmp4-to"
            value={recorder.fmp4StreamTimeout}
            onChange={(e) =>
              onChange({ ...recorder, fmp4StreamTimeout: Number(e.target.value) })
            }
            className="min-h-10 w-full rounded-md border px-3 py-1.5 text-sm sm:min-h-0 sm:w-64"
            style={inputStyle}
          >
            {TIMEOUT_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div
          className="flex flex-col gap-2 rounded-lg border px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <label htmlFor="set-read-to" className="text-sm font-medium">
            讀取串流逾時
          </label>
          <select
            id="set-read-to"
            value={recorder.readTimeout}
            onChange={(e) =>
              onChange({ ...recorder, readTimeout: Number(e.target.value) })
            }
            className="min-h-10 w-full rounded-md border px-3 py-1.5 text-sm sm:min-h-0 sm:w-64"
            style={inputStyle}
          >
            {TIMEOUT_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div
          className="flex flex-col gap-2 rounded-lg border px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <label htmlFor="set-disconn-to" className="text-sm font-medium">
            斷線重連等待上限
          </label>
          <select
            id="set-disconn-to"
            value={recorder.disconnectionTimeout}
            onChange={(e) =>
              onChange({
                ...recorder,
                disconnectionTimeout: Number(e.target.value),
              })
            }
            className="min-h-10 w-full rounded-md border px-3 py-1.5 text-sm sm:min-h-0 sm:w-64"
            style={inputStyle}
          >
            {DISCONNECTION_TIMEOUT_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div
          className="flex flex-col gap-2 rounded-lg border px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <label htmlFor="set-buffer" className="text-sm font-medium">
            磁碟寫入緩衝大小
          </label>
          <select
            id="set-buffer"
            value={recorder.bufferSize}
            onChange={(e) =>
              onChange({ ...recorder, bufferSize: Number(e.target.value) })
            }
            className="min-h-10 w-full rounded-md border px-3 py-1.5 text-sm sm:min-h-0 sm:w-64"
            style={inputStyle}
          >
            {BUFFER_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div
          className="flex flex-col gap-2 rounded-lg border px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <label htmlFor="set-cover-strat" className="text-sm font-medium">
            封面儲存策略
          </label>
          <select
            id="set-cover-strat"
            value={recorder.coverSaveStrategy}
            onChange={(e) =>
              onChange({
                ...recorder,
                coverSaveStrategy: e.target.value as Settings['recorder']['coverSaveStrategy'],
              })
            }
            className="min-h-10 w-full rounded-md border px-3 py-1.5 text-sm sm:min-h-0 sm:w-64"
            style={inputStyle}
          >
            {COVER_SAVE_STRATEGY_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div
          className="rounded-lg border px-3 py-2.5 sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <div className="flex items-center justify-between gap-4">
            <span className="text-sm font-medium">同時下載並儲存封面</span>
            <button
              type="button"
              role="switch"
              aria-checked={recorder.saveCover}
              aria-label="同時下載並儲存封面"
              onClick={() => onChange({ ...recorder, saveCover: !recorder.saveCover })}
              className="app-switch shrink-0"
            >
              <span className="app-switch-thumb" />
            </button>
          </div>

          {recorder.saveCover && (
            <div
              className="mt-3 flex items-center justify-between gap-3 border-t pt-3 pl-2 sm:gap-4 sm:pl-3"
              style={{ borderColor: 'var(--border-subtle)' }}
            >
              <div className="min-w-0">
                <div className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                  將非 16:9 封面自動補齊為 16:9
                </div>
                <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  關閉則保留原始比例封面圖（不進行補邊轉檔）
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={recorder.coverWidescreen ?? true}
                aria-label="將非 16:9 封面自動補齊為 16:9"
                onClick={() =>
                  onChange({
                    ...recorder,
                    coverWidescreen: !(recorder.coverWidescreen ?? true),
                  })
                }
                className="app-switch shrink-0"
              >
                <span className="app-switch-thumb" />
              </button>
            </div>
          )}
        </div>

        <div
          className="flex items-center justify-between gap-3 rounded-lg border px-3 py-2.5 sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <div className="min-w-0">
            <div className="text-sm font-medium">恢復錄製時優先沿用真原畫</div>
            <div className="text-xs leading-relaxed" style={{ color: 'var(--text-muted)' }}>
              從跳過狀態恢復或斷流重連時優先延續已知的真原畫串流，避免降級為二壓流
            </div>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={recorder.preferOriginStream ?? true}
            aria-label="恢復錄製時優先沿用真原畫"
            onClick={() =>
              onChange({
                ...recorder,
                preferOriginStream: !(recorder.preferOriginStream ?? true),
              })
            }
            className="app-switch shrink-0"
          >
            <span className="app-switch-thumb" />
          </button>
        </div>

        <div
          className="flex flex-col gap-2 rounded-lg border px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <div className="min-w-0">
            <label htmlFor="set-hevc-strategy" className="block text-sm font-medium">
              H.265（HEVC）省空間策略
            </label>
            <div className="text-xs leading-relaxed" style={{ color: 'var(--text-muted)' }}>
              適用於 fMP4 串流；「僅二壓時切 H.265」在真原畫維持 H.264，「優先使用 H.265」可大幅降低硬碟寫入，不支援或異常時自動退回 H.264
            </div>
          </div>
          <select
            id="set-hevc-strategy"
            value={recorder.hevcStrategy ?? 'off'}
            onChange={(e) =>
              onChange({
                ...recorder,
                hevcStrategy: e.target.value as HevcStrategy,
              })
            }
            className="min-h-10 w-full shrink-0 rounded-md border px-3 py-1.5 text-sm sm:min-h-0 sm:w-64"
            style={inputStyle}
          >
            {HEVC_STRATEGY_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div
          className="space-y-2 rounded-lg border px-3 py-2.5 sm:px-4 sm:py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <label htmlFor="set-title-filter-patterns" className="block text-sm font-medium">
            標題不錄製規則（每行一條）
          </label>
          <textarea
            id="set-title-filter-patterns"
            rows={4}
            value={recorder.titleFilterPatterns ?? ''}
            onChange={(e) =>
              onChange({
                ...recorder,
                titleFilterPatterns: e.target.value,
              })
            }
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            placeholder="留空代表停用；例如：雜談 或 ^(?!.*[歌唱]).*(?:王者|火影)"
            className="font-mono w-full rounded-md border px-3 py-2 text-xs leading-relaxed"
            style={inputStyle}
          />
          <p className="text-xs leading-relaxed" style={{ color: 'var(--text-muted)' }}>
            每行一條規則，支援一般關鍵字或正規表示式（不分大小寫）；留空代表停用。開播或中途改標題命中時會自動跳過，已錄檔案會保留。
          </p>
        </div>
      </div>

      <div className="flex justify-end pt-2">
        <button
          type="submit"
          disabled={saving}
          className="inline-flex min-h-[42px] w-full items-center justify-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60 sm:min-h-0 sm:w-auto"
          style={{ background: 'var(--accent-strong)' }}
        >
          <Save aria-hidden="true" className="h-4 w-4" />
          {saving ? '儲存中...' : '儲存錄製設定'}
        </button>
      </div>
    </form>
  );
}
