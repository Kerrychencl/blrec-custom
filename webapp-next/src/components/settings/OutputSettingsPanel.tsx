import { useState, type FormEvent } from 'react';
import { FolderCheck, RotateCcw, Save } from 'lucide-react';
import {
  PATH_TEMPLATE_DEFAULT,
  PATH_TEMPLATE_PATTERN,
  PATH_TEMPLATE_VARIABLES,
} from '../../lib/constants';
import { formatBytes, formatDuration } from '../../lib/format';
import type { Settings } from '../../types/api';

const inputStyle = {
  background: 'var(--bg-subtle)',
  borderColor: 'var(--border-strong)',
  color: 'var(--text-primary)',
};

interface OutputSettingsPanelProps {
  output: Settings['output'];
  onChange: (next: Settings['output']) => void;
  saving: boolean;
  validatingDir: boolean;
  onValidateDir: (path: string) => void;
  onSave: (output: Settings['output']) => Promise<void>;
  mpvInfo?: { resolved: string; source: 'setting' | 'env' | 'path' | 'none' } | null;
}

export function OutputSettingsPanel({
  output,
  onChange,
  saving,
  validatingDir,
  onValidateDir,
  onSave,
  mpvInfo,
}: OutputSettingsPanelProps) {
  const [pathError, setPathError] = useState('');

  return (
    <form
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        if (!PATH_TEMPLATE_PATTERN.test(output.pathTemplate)) {
          setPathError('路徑範本格式無效，請確認變數名稱與路徑字元是否合法。');
          return;
        }
        setPathError('');
        void onSave(output);
      }}
      className="space-y-4"
    >
      <div>
        <label htmlFor="set-out-dir" className="mb-1 block text-xs font-medium">
          錄影檔案輸出目錄
        </label>
        <input
          id="set-out-dir"
          type="text"
          required
          value={output.outDir}
          onChange={(e) => onChange({ ...output, outDir: e.target.value })}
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
            onClick={() => onValidateDir(output.outDir)}
            className="inline-flex min-h-10 items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:min-h-0"
            style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
          >
            <FolderCheck aria-hidden="true" className="h-3.5 w-3.5" />
            {validatingDir ? '驗證中...' : '驗證目錄權限'}
          </button>
        </div>
        <p className="mt-1.5 text-xs" style={{ color: 'var(--warn)' }}>
          注意：變更輸出目錄後，程式可能會重新啟動以套用路徑。
        </p>
      </div>

      <div>
        <label htmlFor="set-path-tpl" className="mb-1 block text-xs font-medium">
          檔案路徑與檔名範本
        </label>
        <input
          id="set-path-tpl"
          type="text"
          required
          value={output.pathTemplate}
          onChange={(e) => {
            onChange({ ...output, pathTemplate: e.target.value });
            if (pathError) setPathError('');
          }}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className="font-mono-num w-full rounded-md border px-3 py-2 text-xs"
          style={inputStyle}
        />
        {pathError && (
          <p role="alert" className="mt-1 text-xs" style={{ color: 'var(--danger)' }}>
            {pathError}
          </p>
        )}
        <div className="mt-2">
          <button
            type="button"
            onClick={() => {
              onChange({ ...output, pathTemplate: PATH_TEMPLATE_DEFAULT });
              setPathError('');
            }}
            className="inline-flex min-h-10 items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] sm:min-h-0"
            style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
          >
            <RotateCcw aria-hidden="true" className="h-3.5 w-3.5" />
            恢復預設範本
          </button>
        </div>
        <div className="mt-2 flex flex-wrap gap-1.5">
          {PATH_TEMPLATE_VARIABLES.map((v) => (
            <button
              key={v.name}
              type="button"
              title={`點擊插入 {${v.name}}（${v.desc}）`}
              onClick={() =>
                onChange({
                  ...output,
                  pathTemplate: `${output.pathTemplate}{${v.name}}`,
                })
              }
              className="font-mono-num rounded border px-2.5 py-1.5 text-xs hover:bg-[var(--bg-hover)] sm:px-1.5 sm:py-0.5"
              style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-secondary)' }}
            >
              {`{${v.name}}`} <span className="opacity-65">{v.desc}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="set-filesize" className="mb-1 block text-xs font-medium">
            單檔大小分段上限（位元組，0 為不限）
          </label>
          <input
            id="set-filesize"
            type="number"
            min={0}
            max={1073731086581}
            value={output.filesizeLimit}
            onChange={(e) =>
              onChange({
                ...output,
                filesizeLimit: Math.max(0, Number(e.target.value) || 0),
              })
            }
            className="font-mono-num w-full rounded-md border px-3 py-2 text-sm"
            style={inputStyle}
          />
          <p className="mt-1 text-xs" style={{ color: 'var(--text-muted)' }}>
            目前設定：{output.filesizeLimit > 0 ? formatBytes(output.filesizeLimit, 2) : '不限制'}
          </p>
        </div>

        <div>
          <label htmlFor="set-duration" className="mb-1 block text-xs font-medium">
            單檔時長分段上限（秒，0 為不限）
          </label>
          <input
            id="set-duration"
            type="number"
            min={0}
            max={359999}
            value={output.durationLimit}
            onChange={(e) =>
              onChange({
                ...output,
                durationLimit: Math.max(0, Number(e.target.value) || 0),
              })
            }
            className="font-mono-num w-full rounded-md border px-3 py-2 text-sm"
            style={inputStyle}
          />
          <p className="mt-1 text-xs" style={{ color: 'var(--text-muted)' }}>
            目前設定：{output.durationLimit > 0 ? formatDuration(output.durationLimit) : '不限制'}
          </p>
        </div>
      </div>

      <div
        className="flex items-center justify-between gap-3 rounded-lg border p-3 sm:p-3.5"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <div className="min-w-0">
          <div className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
            檔名轉台灣繁體（僅轉字體）
          </div>
          <div className="mt-0.5 text-xs" style={{ color: 'var(--text-muted)' }}>
            僅轉換輸出資料夾與檔名中的主播名、標題與分區（s2tw，不替換慣用詞），不影響資料庫與歷史查詢原名。
          </div>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={Boolean(output.convertFilenameToTw)}
          aria-label="檔名轉台灣繁體（僅轉字體）"
          onClick={() =>
            onChange({
              ...output,
              convertFilenameToTw: !Boolean(output.convertFilenameToTw),
            })
          }
          className="app-switch shrink-0"
        >
          <span className="app-switch-thumb" />
        </button>
      </div>

      <div className="border-t pt-4" style={{ borderColor: 'var(--border-subtle)' }}>
        <label htmlFor="set-mpv-path" className="mb-1 block text-xs font-medium">
          MPV 播放器路徑（選填，影片體檢點擊跳轉用）
        </label>
        <input
          id="set-mpv-path"
          type="text"
          value={output.mpvPath ?? ''}
          onChange={(e) => onChange({ ...output, mpvPath: e.target.value })}
          placeholder="留空將自動偵測（依序檢查環境變數 BLREC_MPV_PATH 與系統 PATH）"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className="font-mono-num w-full rounded-md border px-3 py-2 text-xs"
          style={inputStyle}
        />
        <p
          className="mt-1.5 break-all text-xs"
          style={{
            color:
              mpvInfo && mpvInfo.resolved
                ? 'var(--ok)'
                : mpvInfo
                  ? 'var(--warn)'
                  : 'var(--text-muted)',
          }}
        >
          {!mpvInfo
            ? '留空時會自動從系統環境偵測 mpv；若未安裝在系統路徑可在此填入 mpv.exe 完整路徑。'
            : mpvInfo.resolved
              ? `目前已偵測到：${mpvInfo.resolved}（來源：${
                  mpvInfo.source === 'setting'
                    ? '系統設定'
                    : mpvInfo.source === 'env'
                      ? '環境變數 BLREC_MPV_PATH'
                      : '系統 PATH 自動偵測'
                }）`
              : '目前尚未偵測到可用的 mpv 執行檔；可將 mpv 加入系統 PATH 或在此填入 mpv.exe 完整路徑。'}
        </p>
      </div>

      <div className="flex justify-end pt-2">
        <button
          type="submit"
          disabled={saving}
          className="inline-flex min-h-[42px] w-full items-center justify-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60 sm:min-h-0 sm:w-auto"
          style={{ background: 'var(--accent-strong)' }}
        >
          <Save aria-hidden="true" className="h-4 w-4" />
          {saving ? '儲存中...' : '儲存檔案輸出設定'}
        </button>
      </div>
    </form>
  );
}
