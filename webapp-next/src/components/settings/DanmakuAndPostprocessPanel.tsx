import type { FormEvent } from 'react';
import { Save } from 'lucide-react';
import { DELETE_STRATEGY_OPTIONS } from '../../lib/constants';
import type { Settings } from '../../types/api';

const inputStyle = {
  background: 'var(--bg-subtle)',
  borderColor: 'var(--border-strong)',
  color: 'var(--text-primary)',
};

interface DanmakuSettingsPanelProps {
  danmaku: Settings['danmaku'];
  onChange: (next: Settings['danmaku']) => void;
  saving: boolean;
  onSave: (danmaku: Settings['danmaku']) => Promise<void>;
}

export function DanmakuSettingsPanel({
  danmaku,
  onChange,
  saving,
  onSave,
}: DanmakuSettingsPanelProps) {
  return (
    <form
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        void onSave(danmaku);
      }}
      className="space-y-4"
    >
      <div className="flex flex-col gap-2.5">
        {(
          [
            ['recordGiftSend', '記錄禮物', '將付費禮物紀錄寫入彈幕 XML 檔案'],
            ['recordFreeGifts', '記錄免費禮物', '將辣條、小心心等免費禮物寫入彈幕檔'],
            ['recordGuardBuy', '記錄上艦', '將艦長／提督／總督購買紀錄寫入彈幕檔'],
            ['recordSuperChat', '記錄 Super Chat', '將醒目留言內容與金額寫入彈幕檔'],
            ['danmuUname', '彈幕前顯示使用者名稱', '以「使用者名稱: 彈幕內容」格式輸出'],
            ['saveRawDanmaku', '儲存原始彈幕檔', '另存完整 JSON Lines 原始封包供除錯分析'],
          ] as const
        ).map(([key, title, desc]) => (
          <div
            key={key}
            className="flex items-center justify-between gap-3 rounded-lg border p-3 sm:p-3.5"
            style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
          >
            <div className="min-w-0">
              <div className="text-sm font-medium">{title}</div>
              <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                {desc}
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={danmaku[key]}
              aria-label={title}
              onClick={() => onChange({ ...danmaku, [key]: !danmaku[key] })}
              className="app-switch shrink-0"
            >
              <span className="app-switch-thumb" />
            </button>
          </div>
        ))}
      </div>

      <div className="flex justify-end pt-2">
        <button
          type="submit"
          disabled={saving}
          className="inline-flex min-h-[42px] w-full items-center justify-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60 sm:min-h-0 sm:w-auto"
          style={{ background: 'var(--accent-strong)' }}
        >
          <Save aria-hidden="true" className="h-4 w-4" />
          {saving ? '儲存中...' : '儲存彈幕設定'}
        </button>
      </div>
    </form>
  );
}

interface PostprocessingSettingsPanelProps {
  postprocessing: Settings['postprocessing'];
  onChange: (next: Settings['postprocessing']) => void;
  saving: boolean;
  onSave: (postprocessing: Settings['postprocessing']) => Promise<void>;
}

export function PostprocessingSettingsPanel({
  postprocessing,
  onChange,
  saving,
  onSave,
}: PostprocessingSettingsPanelProps) {
  return (
    <form
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        void onSave(postprocessing);
      }}
      className="space-y-4"
    >
      <div className="flex flex-col gap-2.5">
        <div
          className="flex items-center justify-between gap-3 rounded-lg border p-3 sm:p-3.5"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <div className="min-w-0">
            <div className="text-sm font-medium">錄製完成後自動轉封裝為 MP4</div>
            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
              使用 FFmpeg 無損轉封裝，相容大多數播放器與剪輯軟體
            </div>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={postprocessing.remuxToMp4}
            aria-label="錄製完成後自動轉封裝為 MP4"
            onClick={() =>
              onChange({
                ...postprocessing,
                remuxToMp4: !postprocessing.remuxToMp4,
              })
            }
            className="app-switch shrink-0"
          >
            <span className="app-switch-thumb" />
          </button>
        </div>

        <div
          className="flex items-center justify-between gap-3 rounded-lg border p-3 sm:p-3.5"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <div className="min-w-0">
            <div className="text-sm font-medium">寫入額外中繼資料與關鍵影格索引</div>
            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
              修正 FLV 拖曳進度條並寫入主播標題、開播時間等標籤
            </div>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={postprocessing.injectExtraMetadata}
            aria-label="寫入額外中繼資料與關鍵影格索引"
            onClick={() =>
              onChange({
                ...postprocessing,
                injectExtraMetadata: !postprocessing.injectExtraMetadata,
              })
            }
            className="app-switch shrink-0"
          >
            <span className="app-switch-thumb" />
          </button>
        </div>
      </div>

      <div className="max-w-sm">
        <label htmlFor="set-delete-src" className="mb-1 block text-xs font-medium">
          轉封裝後來源檔刪除策略
        </label>
        <select
          id="set-delete-src"
          value={postprocessing.deleteSource}
          onChange={(e) =>
            onChange({
              ...postprocessing,
              deleteSource: e.target.value as Settings['postprocessing']['deleteSource'],
            })
          }
          className="w-full rounded-md border px-3 py-2 text-sm"
          style={inputStyle}
        >
          {DELETE_STRATEGY_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </div>

      <div className="flex justify-end pt-2">
        <button
          type="submit"
          disabled={saving}
          className="inline-flex min-h-[42px] w-full items-center justify-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60 sm:min-h-0 sm:w-auto"
          style={{ background: 'var(--accent-strong)' }}
        >
          <Save aria-hidden="true" className="h-4 w-4" />
          {saving ? '儲存中...' : '儲存檔案處理設定'}
        </button>
      </div>
    </form>
  );
}
