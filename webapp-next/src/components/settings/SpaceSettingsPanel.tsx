import type { FormEvent } from 'react';
import { FolderSync, Save } from 'lucide-react';
import {
  SPACE_CHECK_INTERVAL_OPTIONS,
  SPACE_OVERFLOW_RESERVE_OPTIONS,
  SPACE_THRESHOLD_OPTIONS,
} from '../../lib/constants';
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
  const overflowDir = space.overflowDir ?? '';
  const overflowReserve = space.overflowReserve ?? 20 * 1024 ** 3;
  const overflowFallbackDelete = space.overflowFallbackDelete ?? false;
  const earlyRemuxHeadroom = space.earlyRemuxHeadroom ?? true;
  const overflowEnabled = overflowDir.trim().length > 0;

  return (
    <form
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        void onSave({
          ...space,
          overflowDir: overflowDir.trim(),
          overflowReserve,
          overflowFallbackDelete,
          earlyRemuxHeadroom,
        });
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
            className="min-h-10 w-full rounded-md border px-3 py-2 text-sm sm:min-h-0"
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
            className="min-h-10 w-full rounded-md border px-3 py-2 text-sm sm:min-h-0"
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
        className="flex items-center justify-between gap-3 rounded-lg border p-3 sm:gap-4 sm:p-4"
        style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
      >
        <div className="min-w-0">
          <div className="text-sm font-medium">錄製中提早預留轉檔空間（建議開啟）</div>
          <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
            自動將目前錄製中與待轉檔檔案的 1.2 倍容量加入警戒水位，提早於錄製階段觸發空間處理，避免等到轉檔才突然爆硬碟。
          </div>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={earlyRemuxHeadroom}
          aria-label="錄製中提早預留轉檔空間"
          onClick={() => onChange({ ...space, earlyRemuxHeadroom: !earlyRemuxHeadroom })}
          className="app-switch shrink-0"
        >
          <span className="app-switch-thumb" />
        </button>
      </div>

      <div
        className="space-y-3.5 rounded-lg border p-3 sm:p-4"
        style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
      >
        <div className="flex items-center gap-2">
          <FolderSync aria-hidden="true" className="h-4 w-4 shrink-0" style={{ color: 'var(--accent)' }} />
          <div>
            <div className="text-sm font-semibold">備用硬碟自動搬移（優先搬移、不刪檔）</div>
            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
              主硬碟低於水位時，優先把已錄完的舊錄播整組搬到另一顆硬碟；目標資料夾不存在時會自動建立，並保留原有主播子資料夾。
            </div>
          </div>
        </div>

        <div className="grid gap-4 sm:grid-cols-[1fr_13rem]">
          <div>
            <label htmlFor="set-space-overflow-dir" className="mb-1 block text-xs font-medium">
              備用硬碟搬移目錄（留空停用）
            </label>
            <input
              id="set-space-overflow-dir"
              type="text"
              placeholder="例如：D:\blrec-overflow"
              value={overflowDir}
              onChange={(e) => onChange({ ...space, overflowDir: e.target.value })}
              className="font-mono-num min-h-10 w-full rounded-md border px-3 py-2 text-sm sm:min-h-0"
              style={{
                background: 'var(--bg-surface)',
                borderColor: 'var(--border-strong)',
                color: 'var(--text-primary)',
              }}
            />
            <p className="mt-1 text-xs" style={{ color: 'var(--text-muted)' }}>
              請填寫與主錄播不同磁碟機的路徑；搬移採「複製驗證大小後再刪原檔」，斷電也不會丟檔。
            </p>
          </div>

          <div>
            <label htmlFor="set-space-overflow-reserve" className="mb-1 block text-xs font-medium">
              備用硬碟保留安全空間
            </label>
            <select
              id="set-space-overflow-reserve"
              value={overflowReserve}
              disabled={!overflowEnabled}
              onChange={(e) => onChange({ ...space, overflowReserve: Number(e.target.value) })}
              className="min-h-10 w-full rounded-md border px-3 py-2 text-sm disabled:opacity-50 sm:min-h-0"
              style={{
                background: 'var(--bg-surface)',
                borderColor: 'var(--border-strong)',
                color: 'var(--text-primary)',
              }}
            >
              {SPACE_OVERFLOW_RESERVE_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div
          className="flex items-center justify-between gap-3 rounded-md border px-3 py-2.5 sm:gap-4"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}
        >
          <div className="min-w-0">
            <div className="text-xs font-medium">備用硬碟已滿或搬移失敗時，退回刪除舊檔</div>
            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
              預設關閉：備用硬碟空間不足或磁碟機未就緒時僅發送通知警告，絕不偷偷刪檔。需同時開啟下方「自動刪除」才會生效。
            </div>
          </div>
          <button
            type="button"
            role="switch"
            disabled={!overflowEnabled}
            aria-checked={overflowFallbackDelete}
            aria-label="備用硬碟已滿或搬移失敗時退回刪除舊檔"
            onClick={() =>
              onChange({ ...space, overflowFallbackDelete: !overflowFallbackDelete })
            }
            className="app-switch shrink-0 disabled:opacity-50"
          >
            <span className="app-switch-thumb" />
          </button>
        </div>
      </div>

      <div
        className="flex items-center justify-between gap-3 rounded-lg border p-3 sm:gap-4 sm:p-4"
        style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
      >
        <div className="min-w-0">
          <div className="text-sm font-medium">空間不足時自動刪除最舊的錄影檔案</div>
          <div className="text-xs" style={{ color: 'var(--warn)' }}>
            請謹慎啟用：若未設定備用搬移目錄（或同時開啟上方退回刪除），低於門檻時將永久刪除較早的錄影檔案。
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
          className="inline-flex min-h-[42px] w-full items-center justify-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60 sm:min-h-0 sm:w-auto"
          style={{ background: 'var(--accent-strong)' }}
        >
          <Save aria-hidden="true" className="h-4 w-4" />
          {saving ? '儲存中...' : '儲存硬碟空間設定'}
        </button>
      </div>
    </form>
  );
}
