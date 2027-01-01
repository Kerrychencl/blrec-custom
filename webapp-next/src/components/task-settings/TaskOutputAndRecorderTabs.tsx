import { Pencil, RotateCcw } from 'lucide-react';
import {
  BUFFER_OPTIONS,
  COVER_SAVE_STRATEGY_OPTIONS,
  DISCONNECTION_TIMEOUT_OPTIONS,
  HEVC_STRATEGY_OPTIONS,
  PATH_TEMPLATE_VARIABLES,
  QUALITY_OPTIONS,
  RECORDING_MODE_OPTIONS,
  STREAM_FORMAT_OPTIONS,
  TIMEOUT_OPTIONS,
} from '../../lib/constants';
import type { HevcStrategy, Settings, TaskOptions } from '../../types/api';

export type SectionKey = keyof TaskOptions;

export function getOverrideInputStyle(inherited: boolean) {
  return {
    background: 'var(--bg-subtle)',
    borderColor: inherited ? 'var(--border-subtle)' : 'var(--border-strong)',
    color: inherited ? 'var(--text-muted)' : 'var(--text-primary)',
    opacity: inherited ? 0.72 : 1,
  };
}

interface OverrideControlProps {
  className?: string;
  inherited: boolean;
  onEnableCustom: () => void;
  onResetGlobal: () => void;
}

export function OverrideControl({
  className = '',
  inherited,
  onEnableCustom,
  onResetGlobal,
}: OverrideControlProps) {
  if (inherited) {
    return (
      <div className={`inline-flex items-center gap-1.5 ${className}`}>
        <span className="text-xs" style={{ color: 'var(--text-muted)' }}>
          繼承全域
        </span>
        <button
          type="button"
          onClick={onEnableCustom}
          className="inline-flex min-h-8 items-center gap-1 rounded border px-2.5 py-1 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] sm:min-h-0 sm:px-1.5 sm:py-0.5"
          style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
          title="解鎖此項目以進行單房自訂"
        >
          <Pencil aria-hidden="true" className="h-3 w-3" />
          自訂
        </button>
      </div>
    );
  }
  return (
    <button
      type="button"
      onClick={onResetGlobal}
      className={`inline-flex min-h-8 items-center gap-1 rounded px-2.5 py-1 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] sm:min-h-0 sm:px-1.5 sm:py-0.5 ${className}`}
      style={{ color: 'var(--accent-strong)' }}
      title="清除單房覆寫，恢復使用全域設定"
    >
      <RotateCcw aria-hidden="true" className="h-3 w-3" />
      恢復全域
    </button>
  );
}

interface SwitchRowProps {
  label: string;
  checked: boolean;
  inherited: boolean;
  onEnableCustom: () => void;
  onResetGlobal: () => void;
  onToggle: (next: boolean) => void;
}

export function SwitchRow({
  label,
  checked,
  inherited,
  onEnableCustom,
  onResetGlobal,
  onToggle,
}: SwitchRowProps) {
  return (
    <div
      className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-md border px-3 py-2.5 sm:flex sm:items-center sm:justify-between sm:py-2"
      style={{ borderColor: 'var(--border-subtle)' }}
    >
      <span
        className="order-1 min-w-0 text-xs font-medium sm:order-none"
        style={{ color: inherited ? 'var(--text-muted)' : 'var(--text-primary)' }}
      >
        {label}
      </span>
      <div className="contents sm:flex sm:shrink-0 sm:items-center sm:gap-2.5">
        <OverrideControl
          inherited={inherited}
          onEnableCustom={onEnableCustom}
          onResetGlobal={onResetGlobal}
          className="col-span-2 order-3 justify-self-end sm:order-none"
        />
        <button
          type="button"
          role="switch"
          aria-checked={checked}
          aria-label={label}
          disabled={inherited}
          onClick={() => onToggle(!checked)}
          className="app-switch order-2 shrink-0 justify-self-end disabled:opacity-45 sm:order-none"
        >
          <span className="app-switch-thumb" />
        </button>
      </div>
    </div>
  );
}

export interface TaskTabHelpers {
  draft: TaskOptions;
  globalSettings: Settings;
  setField: <S extends SectionKey, K extends keyof TaskOptions[S]>(
    section: S,
    key: K,
    value: TaskOptions[S][K]
  ) => void;
  enableCustom: <S extends SectionKey, K extends keyof TaskOptions[S]>(
    section: S,
    key: K
  ) => void;
  isInherited: <S extends SectionKey, K extends keyof TaskOptions[S]>(
    section: S,
    key: K
  ) => boolean;
}

interface TaskOutputTabProps extends TaskTabHelpers {
  pathError: string;
  onClearPathError: () => void;
}

export function TaskOutputTab({
  draft,
  globalSettings,
  setField,
  enableCustom,
  isInherited,
  pathError,
  onClearPathError,
}: TaskOutputTabProps) {
  return (
    <fieldset className="space-y-3 rounded-lg border p-3 sm:p-4" style={{ borderColor: 'var(--border-subtle)' }}>
      <legend className="px-1.5 text-sm font-semibold">檔案輸出覆寫</legend>

      <div>
        <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
          <label htmlFor="task-out-dir" className="text-xs font-medium">
            自訂存檔目錄
          </label>
          <OverrideControl
            inherited={isInherited('output', 'outDir')}
            onEnableCustom={() => enableCustom('output', 'outDir')}
            onResetGlobal={() => setField('output', 'outDir', null)}
          />
        </div>
        <input
          id="task-out-dir"
          type="text"
          disabled={isInherited('output', 'outDir')}
          value={draft.output.outDir ?? globalSettings.output.outDir}
          onChange={(e) => setField('output', 'outDir', e.target.value)}
          placeholder={`跟隨全域設定（目前：${globalSettings.output.outDir}）`}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className="font-mono-num w-full rounded-md border px-3 py-1.5 text-xs"
          style={getOverrideInputStyle(isInherited('output', 'outDir'))}
        />
      </div>

      <div>
        <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
          <label htmlFor="task-path-template" className="text-xs font-medium">
            檔案路徑範本
          </label>
          <OverrideControl
            inherited={isInherited('output', 'pathTemplate')}
            onEnableCustom={() => enableCustom('output', 'pathTemplate')}
            onResetGlobal={() => setField('output', 'pathTemplate', null)}
          />
        </div>
        <input
          id="task-path-template"
          type="text"
          disabled={isInherited('output', 'pathTemplate')}
          value={draft.output.pathTemplate ?? globalSettings.output.pathTemplate}
          onChange={(e) => {
            setField('output', 'pathTemplate', e.target.value);
            if (pathError) onClearPathError();
          }}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className="font-mono-num w-full rounded-md border px-3 py-1.5 text-xs"
          style={getOverrideInputStyle(isInherited('output', 'pathTemplate'))}
        />
        {pathError && (
          <p role="alert" className="mt-1 text-xs" style={{ color: 'var(--danger)' }}>
            {pathError}
          </p>
        )}
        <p className="mt-1 break-words text-xs" style={{ color: 'var(--text-muted)' }}>
          可用變數：{PATH_TEMPLATE_VARIABLES.map((v) => `{${v.name}}`).join(' ')}
        </p>
      </div>

      <div className="flex flex-col gap-3">
        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-filesize-limit" className="text-xs font-medium">
              單檔大小上限（位元組，0 為不限）
            </label>
            <OverrideControl
              inherited={isInherited('output', 'filesizeLimit')}
              onEnableCustom={() => enableCustom('output', 'filesizeLimit')}
              onResetGlobal={() => setField('output', 'filesizeLimit', null)}
            />
          </div>
          <input
            id="task-filesize-limit"
            type="number"
            min={0}
            max={1073731086581}
            disabled={isInherited('output', 'filesizeLimit')}
            value={draft.output.filesizeLimit ?? globalSettings.output.filesizeLimit}
            onChange={(e) =>
              setField('output', 'filesizeLimit', Math.max(0, Number(e.target.value) || 0))
            }
            className="font-mono-num w-full rounded-md border px-3 py-1.5 text-sm"
            style={getOverrideInputStyle(isInherited('output', 'filesizeLimit'))}
          />
        </div>

        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-duration-limit" className="text-xs font-medium">
              單檔時長上限（秒，0 為不限）
            </label>
            <OverrideControl
              inherited={isInherited('output', 'durationLimit')}
              onEnableCustom={() => enableCustom('output', 'durationLimit')}
              onResetGlobal={() => setField('output', 'durationLimit', null)}
            />
          </div>
          <input
            id="task-duration-limit"
            type="number"
            min={0}
            max={359999}
            disabled={isInherited('output', 'durationLimit')}
            value={draft.output.durationLimit ?? globalSettings.output.durationLimit}
            onChange={(e) =>
              setField('output', 'durationLimit', Math.max(0, Number(e.target.value) || 0))
            }
            className="font-mono-num w-full rounded-md border px-3 py-1.5 text-sm"
            style={getOverrideInputStyle(isInherited('output', 'durationLimit'))}
          />
        </div>

        <SwitchRow
          label="檔名轉台灣繁體（僅轉字體）"
          checked={Boolean(
            draft.output.convertFilenameToTw ?? globalSettings.output.convertFilenameToTw
          )}
          inherited={isInherited('output', 'convertFilenameToTw')}
          onEnableCustom={() =>
            setField(
              'output',
              'convertFilenameToTw',
              Boolean(globalSettings.output.convertFilenameToTw)
            )
          }
          onResetGlobal={() => setField('output', 'convertFilenameToTw', null)}
          onToggle={(next) => setField('output', 'convertFilenameToTw', next)}
        />
      </div>
    </fieldset>
  );
}

export function TaskRecorderTab({
  draft,
  globalSettings,
  setField,
  enableCustom,
  isInherited,
}: TaskTabHelpers) {
  return (
    <fieldset className="space-y-3 rounded-lg border p-3 sm:p-4" style={{ borderColor: 'var(--border-subtle)' }}>
      <legend className="px-1.5 text-sm font-semibold">錄製參數覆寫</legend>

      <div className="flex flex-col gap-3">
        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-stream-format" className="text-xs font-medium">
              串流格式
            </label>
            <OverrideControl
              inherited={isInherited('recorder', 'streamFormat')}
              onEnableCustom={() => enableCustom('recorder', 'streamFormat')}
              onResetGlobal={() => setField('recorder', 'streamFormat', null)}
            />
          </div>
          <select
            id="task-stream-format"
            disabled={isInherited('recorder', 'streamFormat')}
            value={draft.recorder.streamFormat ?? globalSettings.recorder.streamFormat}
            onChange={(e) =>
              setField('recorder', 'streamFormat', e.target.value as Settings['recorder']['streamFormat'])
            }
            className="w-full rounded-md border px-2.5 py-1.5 text-sm"
            style={getOverrideInputStyle(isInherited('recorder', 'streamFormat'))}
          >
            {STREAM_FORMAT_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-recording-mode" className="text-xs font-medium">
              錄製模式
            </label>
            <OverrideControl
              inherited={isInherited('recorder', 'recordingMode')}
              onEnableCustom={() => enableCustom('recorder', 'recordingMode')}
              onResetGlobal={() => setField('recorder', 'recordingMode', null)}
            />
          </div>
          <select
            id="task-recording-mode"
            disabled={isInherited('recorder', 'recordingMode')}
            value={draft.recorder.recordingMode ?? globalSettings.recorder.recordingMode}
            onChange={(e) =>
              setField('recorder', 'recordingMode', e.target.value as Settings['recorder']['recordingMode'])
            }
            className="w-full rounded-md border px-2.5 py-1.5 text-sm"
            style={getOverrideInputStyle(isInherited('recorder', 'recordingMode'))}
          >
            {RECORDING_MODE_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-quality" className="text-xs font-medium">
              目標畫質
            </label>
            <OverrideControl
              inherited={isInherited('recorder', 'qualityNumber')}
              onEnableCustom={() => enableCustom('recorder', 'qualityNumber')}
              onResetGlobal={() => setField('recorder', 'qualityNumber', null)}
            />
          </div>
          <select
            id="task-quality"
            disabled={isInherited('recorder', 'qualityNumber')}
            value={draft.recorder.qualityNumber ?? globalSettings.recorder.qualityNumber}
            onChange={(e) =>
              setField('recorder', 'qualityNumber', Number(e.target.value) as Settings['recorder']['qualityNumber'])
            }
            className="w-full rounded-md border px-2.5 py-1.5 text-sm"
            style={getOverrideInputStyle(isInherited('recorder', 'qualityNumber'))}
          >
            {QUALITY_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-fmp4-timeout" className="text-xs font-medium">
              fMP4 串流逾時
            </label>
            <OverrideControl
              inherited={isInherited('recorder', 'fmp4StreamTimeout')}
              onEnableCustom={() => enableCustom('recorder', 'fmp4StreamTimeout')}
              onResetGlobal={() => setField('recorder', 'fmp4StreamTimeout', null)}
            />
          </div>
          <select
            id="task-fmp4-timeout"
            disabled={isInherited('recorder', 'fmp4StreamTimeout')}
            value={draft.recorder.fmp4StreamTimeout ?? globalSettings.recorder.fmp4StreamTimeout}
            onChange={(e) => setField('recorder', 'fmp4StreamTimeout', Number(e.target.value))}
            className="w-full rounded-md border px-2.5 py-1.5 text-sm"
            style={getOverrideInputStyle(isInherited('recorder', 'fmp4StreamTimeout'))}
          >
            {TIMEOUT_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-read-timeout" className="text-xs font-medium">
              讀取逾時
            </label>
            <OverrideControl
              inherited={isInherited('recorder', 'readTimeout')}
              onEnableCustom={() => enableCustom('recorder', 'readTimeout')}
              onResetGlobal={() => setField('recorder', 'readTimeout', null)}
            />
          </div>
          <select
            id="task-read-timeout"
            disabled={isInherited('recorder', 'readTimeout')}
            value={draft.recorder.readTimeout ?? globalSettings.recorder.readTimeout}
            onChange={(e) => setField('recorder', 'readTimeout', Number(e.target.value))}
            className="w-full rounded-md border px-2.5 py-1.5 text-sm"
            style={getOverrideInputStyle(isInherited('recorder', 'readTimeout'))}
          >
            {TIMEOUT_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-disconn-timeout" className="text-xs font-medium">
              斷線重連逾時
            </label>
            <OverrideControl
              inherited={isInherited('recorder', 'disconnectionTimeout')}
              onEnableCustom={() => enableCustom('recorder', 'disconnectionTimeout')}
              onResetGlobal={() => setField('recorder', 'disconnectionTimeout', null)}
            />
          </div>
          <select
            id="task-disconn-timeout"
            disabled={isInherited('recorder', 'disconnectionTimeout')}
            value={draft.recorder.disconnectionTimeout ?? globalSettings.recorder.disconnectionTimeout}
            onChange={(e) => setField('recorder', 'disconnectionTimeout', Number(e.target.value))}
            className="w-full rounded-md border px-2.5 py-1.5 text-sm"
            style={getOverrideInputStyle(isInherited('recorder', 'disconnectionTimeout'))}
          >
            {DISCONNECTION_TIMEOUT_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-buffer-size" className="text-xs font-medium">
              寫入緩衝大小
            </label>
            <OverrideControl
              inherited={isInherited('recorder', 'bufferSize')}
              onEnableCustom={() => enableCustom('recorder', 'bufferSize')}
              onResetGlobal={() => setField('recorder', 'bufferSize', null)}
            />
          </div>
          <select
            id="task-buffer-size"
            disabled={isInherited('recorder', 'bufferSize')}
            value={draft.recorder.bufferSize ?? globalSettings.recorder.bufferSize}
            onChange={(e) => setField('recorder', 'bufferSize', Number(e.target.value))}
            className="w-full rounded-md border px-2.5 py-1.5 text-sm"
            style={getOverrideInputStyle(isInherited('recorder', 'bufferSize'))}
          >
            {BUFFER_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-cover-strategy" className="text-xs font-medium">
              封面儲存策略
            </label>
            <OverrideControl
              inherited={isInherited('recorder', 'coverSaveStrategy')}
              onEnableCustom={() => enableCustom('recorder', 'coverSaveStrategy')}
              onResetGlobal={() => setField('recorder', 'coverSaveStrategy', null)}
            />
          </div>
          <select
            id="task-cover-strategy"
            disabled={isInherited('recorder', 'coverSaveStrategy')}
            value={draft.recorder.coverSaveStrategy ?? globalSettings.recorder.coverSaveStrategy}
            onChange={(e) =>
              setField('recorder', 'coverSaveStrategy', e.target.value as Settings['recorder']['coverSaveStrategy'])
            }
            className="w-full rounded-md border px-2.5 py-1.5 text-sm"
            style={getOverrideInputStyle(isInherited('recorder', 'coverSaveStrategy'))}
          >
            {COVER_SAVE_STRATEGY_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        <SwitchRow
          label="儲存直播封面"
          checked={draft.recorder.saveCover ?? globalSettings.recorder.saveCover}
          inherited={isInherited('recorder', 'saveCover')}
          onEnableCustom={() => enableCustom('recorder', 'saveCover')}
          onResetGlobal={() => setField('recorder', 'saveCover', null)}
          onToggle={(next) => setField('recorder', 'saveCover', next)}
        />

        {(draft.recorder.saveCover ?? globalSettings.recorder.saveCover) && (
          <div className="pl-2 sm:pl-3">
            <SwitchRow
              label="將非 16:9 封面自動補齊為 16:9"
              checked={
                draft.recorder.coverWidescreen ??
                globalSettings.recorder.coverWidescreen ??
                true
              }
              inherited={isInherited('recorder', 'coverWidescreen')}
              onEnableCustom={() => enableCustom('recorder', 'coverWidescreen')}
              onResetGlobal={() => setField('recorder', 'coverWidescreen', null)}
              onToggle={(next) => setField('recorder', 'coverWidescreen', next)}
            />
          </div>
        )}

        <SwitchRow
          label="恢復錄製時優先沿用真原畫"
          checked={
            draft.recorder.preferOriginStream ??
            globalSettings.recorder.preferOriginStream ??
            true
          }
          inherited={isInherited('recorder', 'preferOriginStream')}
          onEnableCustom={() =>
            setField(
              'recorder',
              'preferOriginStream',
              globalSettings.recorder.preferOriginStream ?? true
            )
          }
          onResetGlobal={() => setField('recorder', 'preferOriginStream', null)}
          onToggle={(next) => setField('recorder', 'preferOriginStream', next)}
        />

        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-hevc-strategy" className="text-xs font-medium">
              H.265（HEVC）省空間策略
            </label>
            <OverrideControl
              inherited={isInherited('recorder', 'hevcStrategy')}
              onEnableCustom={() =>
                setField('recorder', 'hevcStrategy', globalSettings.recorder.hevcStrategy ?? 'off')
              }
              onResetGlobal={() => setField('recorder', 'hevcStrategy', null)}
            />
          </div>
          <select
            id="task-hevc-strategy"
            disabled={isInherited('recorder', 'hevcStrategy')}
            value={draft.recorder.hevcStrategy ?? globalSettings.recorder.hevcStrategy ?? 'off'}
            onChange={(e) =>
              setField('recorder', 'hevcStrategy', e.target.value as HevcStrategy)
            }
            className="w-full rounded-md border px-2.5 py-1.5 text-xs"
            style={getOverrideInputStyle(isInherited('recorder', 'hevcStrategy'))}
          >
            {HEVC_STRATEGY_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
          <p className="mt-1 break-words text-xs" style={{ color: 'var(--text-muted)' }}>
            適用於 fMP4 串流；「僅二壓時切 H.265」在真原畫維持 H.264，「優先使用 H.265」可大幅降低硬碟寫入，不支援或異常時自動退回 H.264
          </p>
        </div>

        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-title-filter-patterns" className="text-xs font-medium">
              標題不錄製規則（每行一條）
            </label>
            <OverrideControl
              inherited={isInherited('recorder', 'titleFilterPatterns')}
              onEnableCustom={() =>
                setField('recorder', 'titleFilterPatterns', globalSettings.recorder.titleFilterPatterns ?? '')
              }
              onResetGlobal={() => setField('recorder', 'titleFilterPatterns', null)}
            />
          </div>
          <textarea
            id="task-title-filter-patterns"
            rows={4}
            disabled={isInherited('recorder', 'titleFilterPatterns')}
            value={
              draft.recorder.titleFilterPatterns ??
              globalSettings.recorder.titleFilterPatterns ??
              ''
            }
            onChange={(e) => setField('recorder', 'titleFilterPatterns', e.target.value)}
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            placeholder="留空代表停用；例如：雜談 或 ^(?!.*[歌唱]).*(?:王者|火影)"
            className="font-mono w-full rounded-md border px-2.5 py-1.5 text-xs leading-relaxed"
            style={getOverrideInputStyle(isInherited('recorder', 'titleFilterPatterns'))}
          />
          <p className="mt-1 break-words text-xs" style={{ color: 'var(--text-muted)' }}>
            每行一條規則，支援一般關鍵字或正規表示式（不分大小寫）；留空代表停用。開播或中途改標題命中時會自動跳過，已錄檔案會保留。
          </p>
        </div>
      </div>
    </fieldset>
  );
}
