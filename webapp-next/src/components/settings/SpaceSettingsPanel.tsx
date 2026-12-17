import type { FormEvent } from 'react';
import { Save } from 'lucide-react';
import { SPACE_CHECK_INTERVAL_OPTIONS, SPACE_THRESHOLD_OPTIONS } from '../../lib/constants';
import type { Settings } from '../../types/api';

const inputStyle = {
  background: 'var(--bg-subtle)',
  borderColor: 'var(--border-strong)',
  color: 'var(--text-primary)',
};

interface SpaceSettingsPanelProps {
  space: Settings['space'];
  onChange: (next: Settings['space']) => void;
  saving: boolean;
  onSave: (space: Settings['space']) => Promise<void>;
}

export function SpaceSettingsPanel({
  space,
  onChange,
  saving,
  onSave,
}: SpaceSettingsPanelProps) {
  return (
    <form
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        void onSave(space);
      }}
      className="space-y-4"
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="set-space-interval" className="mb-1 block text-xs font-medium">
            磁碟空間檢查間隔
          </label>
          <select
            id="set-space-interval"
            value={space.checkInterval}
            onChange={(e) => onChange({ ...space, checkInterval: Number(e.target.value) })}
            className="w-full rounded-md border px-3 py-2 text-sm"
            style={inputStyle}
          >
            {SPACE_CHECK_INTERVAL_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="set-space-threshold" className="mb-1 block text-xs font-medium">
            剩餘空間警戒門檻
          </label>
          <select
            id="set-space-threshold"
            value={space.spaceThreshold}
            onChange={(e) => onChange({ ...space, spaceThreshold: Number(e.target.value) })}
            className="w-full rounded-md border px-3 py-2 text-sm"
            style={inputStyle}
          >
            {SPACE_THRESHOLD_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div
        className="flex items-center justify-between gap-4 rounded-lg border p-3.5"
        style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
      >
        <div className="min-w-0">
          <div className="text-sm font-medium">空間不足時自動刪除最舊的錄影檔案</div>
          <div className="text-xs" style={{ color: 'var(--warn)' }}>
            請謹慎啟用：低於門檻時將永久刪除較早的錄影檔案以騰出空間。
          </div>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={space.recycleRecords}
          aria-label="空間不足時自動刪除最舊的錄影檔案"
          onClick={() => onChange({ ...space, recycleRecords: !space.recycleRecords })}
          className="app-switch shrink-0"
        >
          <span className="app-switch-thumb" />
        </button>
      </div>

      <div className="flex justify-end pt-2">
        <button
          type="submit"
          disabled={saving}
          className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
          style={{ background: 'var(--accent-strong)' }}
        >
          <Save aria-hidden="true" className="h-4 w-4" />
          {saving ? '儲存中...' : '儲存硬碟空間設定'}
        </button>
      </div>
    </form>
  );
}
