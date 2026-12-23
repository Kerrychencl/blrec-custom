import type { FormEvent } from 'react';
import { FolderCheck, Save } from 'lucide-react';
import { CONSOLE_LOG_LEVEL_OPTIONS } from '../../lib/constants';
import type { Settings } from '../../types/api';

const inputStyle = {
  background: 'var(--bg-subtle)',
  borderColor: 'var(--border-strong)',
  color: 'var(--text-primary)',
};

interface LoggingSettingsPanelProps {
  logging: Settings['logging'];
  onChange: (next: Settings['logging']) => void;
  saving: boolean;
  validatingDir: boolean;
  onValidateDir: (path: string) => void;
  onSave: (logging: Settings['logging']) => Promise<void>;
}

export function LoggingSettingsPanel({
  logging,
  onChange,
  saving,
  validatingDir,
  onValidateDir,
  onSave,
}: LoggingSettingsPanelProps) {
  return (
    <form
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        void onSave(logging);
      }}
      className="space-y-4"
    >
      <div>
        <label htmlFor="set-log-dir" className="mb-1 block text-xs font-medium">
          日誌儲存目錄
        </label>
        <input
          id="set-log-dir"
          type="text"
          required
          value={logging.logDir}
          onChange={(e) => onChange({ ...logging, logDir: e.target.value })}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className="font-mono-num w-full rounded-md border px-3 py-2 text-xs"
          style={inputStyle}
        />
        <div className="mt-2">
          <button
            type="button"
            disabled={validatingDir}
            onClick={() => onValidateDir(logging.logDir)}
            className="inline-flex min-h-10 items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:min-h-0"
            style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
          >
            <FolderCheck aria-hidden="true" className="h-3.5 w-3.5" />
            {validatingDir ? '驗證中...' : '驗證目錄權限'}
          </button>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="set-log-level" className="mb-1 block text-xs font-medium">
            主控台日誌輸出等級
          </label>
          <select
            id="set-log-level"
            value={logging.consoleLogLevel}
            onChange={(e) =>
              onChange({
                ...logging,
                consoleLogLevel: e.target.value as Settings['logging']['consoleLogLevel'],
              })
            }
            className="w-full rounded-md border px-3 py-2 text-sm"
            style={inputStyle}
          >
            {CONSOLE_LOG_LEVEL_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="set-backup-cnt" className="mb-1 block text-xs font-medium">
            歷史日誌保留份數（0–90 天／份）
          </label>
          <input
            id="set-backup-cnt"
            type="number"
            min={0}
            max={90}
            value={logging.backupCount}
            onChange={(e) =>
              onChange({
                ...logging,
                backupCount: Math.max(0, Math.min(90, Number(e.target.value) || 0)),
              })
            }
            className="font-mono-num w-full rounded-md border px-3 py-2 text-sm"
            style={inputStyle}
          />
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
          {saving ? '儲存中...' : '儲存日誌設定'}
        </button>
      </div>
    </form>
  );
}
