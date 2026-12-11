import { useEffect, useRef, useState, type FormEvent } from 'react';
import { CheckCircle2, Pencil, RotateCcw, ShieldCheck, Trash2 } from 'lucide-react';
import { api } from '../api/client';
import { useToast } from '../context/ToastContext';
import {
  BUFFER_OPTIONS,
  COVER_SAVE_STRATEGY_OPTIONS,
  DELETE_STRATEGY_OPTIONS,
  DISCONNECTION_TIMEOUT_OPTIONS,
  PATH_TEMPLATE_PATTERN,
  PATH_TEMPLATE_VARIABLES,
  QUALITY_OPTIONS,
  RECORDING_MODE_OPTIONS,
  STREAM_FORMAT_OPTIONS,
  TIMEOUT_OPTIONS,
} from '../lib/constants';
import type { Settings, TaskOptions } from '../types/api';
import { Modal } from './Modal';

interface TaskSettingsModalProps {
  roomId: number | null;
  roomLabel: string;
  onClose: () => void;
  onSaved: () => void;
  onRemove?: () => void;
}

type SectionKey = keyof TaskOptions;

function isCustomValue(val: unknown): boolean {
  return val !== null && val !== undefined;
}

export function TaskSettingsModal({
  roomId,
  roomLabel,
  onClose,
  onSaved,
  onRemove,
}: TaskSettingsModalProps) {
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testingCookie, setTestingCookie] = useState(false);
  const [globalSettings, setGlobalSettings] = useState<Settings | null>(null);
  const [initialOptions, setInitialOptions] = useState<TaskOptions | null>(null);
  const [draft, setDraft] = useState<TaskOptions | null>(null);
  const [pathError, setPathError] = useState('');
  const { notify } = useToast();
  const onCloseRef = useRef(onClose);
  const notifyRef = useRef(notify);
  onCloseRef.current = onClose;
  notifyRef.current = notify;

  useEffect(() => {
    if (roomId === null) {
      setDraft(null);
      setInitialOptions(null);
      setPathError('');
      return;
    }

    let cancelled = false;
    setLoading(true);
    Promise.all([api.getSettings(), api.getTaskOptions(roomId)])
      .then(([g, opts]) => {
        if (cancelled) return;
        setGlobalSettings(g);
        const normalized: TaskOptions = {
          output: { ...(opts.output ?? {}) },
          header: { ...(opts.header ?? {}) },
          danmaku: { ...(opts.danmaku ?? {}) },
          recorder: { ...(opts.recorder ?? {}) },
          postprocessing: { ...(opts.postprocessing ?? {}) },
        };
        setInitialOptions(structuredClone(normalized));
        setDraft(normalized);
      })
      .catch((err) => {
        if (!cancelled) {
          notifyRef.current(err instanceof Error ? err.message : '無法讀取單房設定', 'error');
          onCloseRef.current();
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [roomId]);

  const setField = <S extends SectionKey, K extends keyof TaskOptions[S]>(
    section: S,
    key: K,
    value: TaskOptions[S][K]
  ) => {
    setDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        [section]: {
          ...prev[section],
          [key]: value,
        },
      };
    });
  };

  const enableCustom = <S extends SectionKey, K extends keyof TaskOptions[S]>(
    section: S,
    key: K
  ) => {
    if (!globalSettings) return;
    const globalSection = globalSettings[section] as unknown as Record<string, unknown>;
    setField(section, key, globalSection[key as string] as TaskOptions[S][K]);
  };

  const isInherited = <S extends SectionKey, K extends keyof TaskOptions[S]>(
    section: S,
    key: K
  ): boolean => {
    if (!draft) return true;
    return !isCustomValue(draft[section][key]);
  };

  const handleTestCookie = async () => {
    if (!draft || !globalSettings) return;
    const cookieVal = draft.header.cookie ?? globalSettings.header.cookie;
    setTestingCookie(true);
    try {
      const res = await api.validateCookie(cookieVal);
      if (res.code === 0) {
        notify(
          `Cookie 有效（UID: ${res.data?.mid ?? '—'}，使用者：${res.data?.uname ?? '—'}）`,
          'success'
        );
      } else {
        notify(`Cookie 驗證失敗：${res.message || res.code}`, 'error');
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Cookie 驗證請求失敗', 'error');
    } finally {
      setTestingCookie(false);
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (roomId === null || !draft || !initialOptions) return;

    const customTpl = draft.output.pathTemplate;
    if (isCustomValue(customTpl) && !PATH_TEMPLATE_PATTERN.test(String(customTpl))) {
      setPathError('路徑範本格式無效，必須包含至少一個合法變數且不可含非法字元。');
      return;
    }
    setPathError('');

    const payload: Partial<TaskOptions> = {};
    const sections: SectionKey[] = ['output', 'header', 'danmaku', 'recorder', 'postprocessing'];
    for (const sec of sections) {
      const curr = draft[sec] as Record<string, unknown>;
      const orig = initialOptions[sec] as Record<string, unknown>;
      const keys = new Set([...Object.keys(curr), ...Object.keys(orig)]);
      const changed: Record<string, unknown> = {};
      for (const k of keys) {
        const cv = curr[k] === undefined ? null : curr[k];
        const ov = orig[k] === undefined ? null : orig[k];
        if (cv !== ov) {
          changed[k] = cv;
        }
      }
      if (Object.keys(changed).length > 0) {
        (payload as Record<string, unknown>)[sec] = changed;
      }
    }

    if (Object.keys(payload).length === 0) {
      onClose();
      return;
    }

    setSaving(true);
    try {
      await api.patchTaskOptions(roomId, payload);
      notify(`已儲存房間 ${roomId} 的單房覆寫設定`, 'success');
      onSaved();
      onClose();
    } catch (err) {
      notify(err instanceof Error ? err.message : '儲存單房設定失敗', 'error');
    } finally {
      setSaving(false);
    }
  };

  const renderOverrideControl = <S extends SectionKey, K extends keyof TaskOptions[S]>(
    section: S,
    key: K
  ) => {
    if (isInherited(section, key)) {
      return (
        <div className="inline-flex items-center gap-1.5">
          <span className="text-xs" style={{ color: 'var(--text-muted)' }}>
            繼承全域
          </span>
          <button
            type="button"
            onClick={() => enableCustom(section, key)}
            className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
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
        onClick={() => setField(section, key, null as TaskOptions[S][K])}
        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
        style={{ color: 'var(--accent-strong)' }}
        title="清除單房覆寫，恢復使用全域設定"
      >
        <RotateCcw aria-hidden="true" className="h-3 w-3" />
        恢復全域
      </button>
    );
  };

  const getInputStyle = (inherited: boolean) => ({
    background: 'var(--bg-subtle)',
    borderColor: inherited ? 'var(--border-subtle)' : 'var(--border-strong)',
    color: inherited ? 'var(--text-muted)' : 'var(--text-primary)',
    opacity: inherited ? 0.72 : 1,
  });

  const renderSwitchRow = <S extends SectionKey, K extends keyof TaskOptions[S]>(
    section: S,
    key: K,
    label: string,
    checked: boolean
  ) => {
    const inherited = isInherited(section, key);
    return (
      <div
        key={String(key)}
        className="flex items-center justify-between gap-2 rounded-md border px-3 py-2"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <span
          className="text-xs font-medium"
          style={{ color: inherited ? 'var(--text-muted)' : 'var(--text-primary)' }}
        >
          {label}
        </span>
        <div className="flex shrink-0 items-center gap-2.5">
          {renderOverrideControl(section, key)}
          <button
            type="button"
            role="switch"
            aria-checked={checked}
            aria-label={label}
            disabled={inherited}
            onClick={() => setField(section, key, !checked as TaskOptions[S][K])}
            className="app-switch disabled:opacity-45"
          >
            <span className="app-switch-thumb" />
          </button>
        </div>
      </div>
    );
  };

  return (
    <Modal
      open={roomId !== null}
      onClose={() => !saving && onClose()}
      title={`單房覆寫設定${roomLabel ? ` — ${roomLabel}` : ''}`}
      subtitle="繼承全域的項目預設為唯讀；點擊「自訂」解鎖編輯，或點擊「恢復全域」清除覆寫"
      size="lg"
      footer={
        <div className="flex w-full items-center justify-between gap-2">
          <div>
            {onRemove && (
              <button
                type="button"
                disabled={saving}
                onClick={onRemove}
                className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm font-medium transition-colors hover:bg-[var(--danger-soft)] disabled:opacity-50"
                style={{ borderColor: 'var(--border-strong)', color: 'var(--danger)' }}
              >
                <Trash2 aria-hidden="true" className="h-4 w-4" />
                移除房間
              </button>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={saving}
              onClick={onClose}
              className="rounded-md border px-3 py-1.5 text-sm font-medium transition-colors hover:bg-[var(--bg-hover)]"
              style={{ borderColor: 'var(--border-strong)' }}
            >
              取消
            </button>
            <button
              type="submit"
              form="task-override-form"
              disabled={loading || saving || !draft}
              className="inline-flex items-center gap-1.5 rounded-md px-4 py-1.5 text-sm font-semibold text-white transition-opacity disabled:opacity-60"
              style={{ background: 'var(--accent-strong)' }}
            >
              <CheckCircle2 aria-hidden="true" className="h-4 w-4" />
              {saving ? '儲存中...' : '儲存覆寫設定'}
            </button>
          </div>
        </div>
      }
    >
      {loading || !draft || !globalSettings ? (
        <div className="py-10 text-center text-sm" style={{ color: 'var(--text-muted)' }}>
          載入單房設定中...
        </div>
      ) : (
        <form id="task-override-form" onSubmit={handleSubmit} className="space-y-6">
          {/* 1. 檔案輸出 */}
          <fieldset className="space-y-3 rounded-lg border p-4" style={{ borderColor: 'var(--border-subtle)' }}>
            <legend className="px-1.5 text-sm font-semibold">檔案輸出覆寫</legend>

            <div>
              <div className="mb-1 flex items-center justify-between gap-2">
                <label htmlFor="task-path-template" className="text-xs font-medium">
                  檔案路徑範本
                </label>
                {renderOverrideControl('output', 'pathTemplate')}
              </div>
              <input
                id="task-path-template"
                type="text"
                disabled={isInherited('output', 'pathTemplate')}
                value={draft.output.pathTemplate ?? globalSettings.output.pathTemplate}
                onChange={(e) => {
                  setField('output', 'pathTemplate', e.target.value);
                  if (pathError) setPathError('');
                }}
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                className="font-mono-num w-full rounded-md border px-3 py-1.5 text-xs"
                style={getInputStyle(isInherited('output', 'pathTemplate'))}
              />
              {pathError && (
                <p role="alert" className="mt-1 text-xs" style={{ color: 'var(--danger)' }}>
                  {pathError}
                </p>
              )}
              <p className="mt-1 text-xs" style={{ color: 'var(--text-muted)' }}>
                可用變數：{PATH_TEMPLATE_VARIABLES.map((v) => `{${v.name}}`).join(' ')}
              </p>
            </div>

            <div className="flex flex-col gap-3">
              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="task-filesize-limit" className="text-xs font-medium">
                    單檔大小上限（位元組，0 為不限）
                  </label>
                  {renderOverrideControl('output', 'filesizeLimit')}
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
                  style={getInputStyle(isInherited('output', 'filesizeLimit'))}
                />
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="task-duration-limit" className="text-xs font-medium">
                    單檔時長上限（秒，0 為不限）
                  </label>
                  {renderOverrideControl('output', 'durationLimit')}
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
                  style={getInputStyle(isInherited('output', 'durationLimit'))}
                />
              </div>
            </div>
          </fieldset>

          {/* 2. 錄製覆寫 */}
          <fieldset className="space-y-3 rounded-lg border p-4" style={{ borderColor: 'var(--border-subtle)' }}>
            <legend className="px-1.5 text-sm font-semibold">錄製參數覆寫</legend>

            <div className="flex flex-col gap-3">
              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="task-stream-format" className="text-xs font-medium">
                    串流格式
                  </label>
                  {renderOverrideControl('recorder', 'streamFormat')}
                </div>
                <select
                  id="task-stream-format"
                  disabled={isInherited('recorder', 'streamFormat')}
                  value={draft.recorder.streamFormat ?? globalSettings.recorder.streamFormat}
                  onChange={(e) =>
                    setField('recorder', 'streamFormat', e.target.value as Settings['recorder']['streamFormat'])
                  }
                  className="w-full rounded-md border px-2.5 py-1.5 text-sm"
                  style={getInputStyle(isInherited('recorder', 'streamFormat'))}
                >
                  {STREAM_FORMAT_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="task-recording-mode" className="text-xs font-medium">
                    錄製模式
                  </label>
                  {renderOverrideControl('recorder', 'recordingMode')}
                </div>
                <select
                  id="task-recording-mode"
                  disabled={isInherited('recorder', 'recordingMode')}
                  value={draft.recorder.recordingMode ?? globalSettings.recorder.recordingMode}
                  onChange={(e) =>
                    setField('recorder', 'recordingMode', e.target.value as Settings['recorder']['recordingMode'])
                  }
                  className="w-full rounded-md border px-2.5 py-1.5 text-sm"
                  style={getInputStyle(isInherited('recorder', 'recordingMode'))}
                >
                  {RECORDING_MODE_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="task-quality" className="text-xs font-medium">
                    目標畫質
                  </label>
                  {renderOverrideControl('recorder', 'qualityNumber')}
                </div>
                <select
                  id="task-quality"
                  disabled={isInherited('recorder', 'qualityNumber')}
                  value={draft.recorder.qualityNumber ?? globalSettings.recorder.qualityNumber}
                  onChange={(e) =>
                    setField('recorder', 'qualityNumber', Number(e.target.value) as Settings['recorder']['qualityNumber'])
                  }
                  className="w-full rounded-md border px-2.5 py-1.5 text-sm"
                  style={getInputStyle(isInherited('recorder', 'qualityNumber'))}
                >
                  {QUALITY_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="task-fmp4-timeout" className="text-xs font-medium">
                    fMP4 串流逾時
                  </label>
                  {renderOverrideControl('recorder', 'fmp4StreamTimeout')}
                </div>
                <select
                  id="task-fmp4-timeout"
                  disabled={isInherited('recorder', 'fmp4StreamTimeout')}
                  value={draft.recorder.fmp4StreamTimeout ?? globalSettings.recorder.fmp4StreamTimeout}
                  onChange={(e) => setField('recorder', 'fmp4StreamTimeout', Number(e.target.value))}
                  className="w-full rounded-md border px-2.5 py-1.5 text-sm"
                  style={getInputStyle(isInherited('recorder', 'fmp4StreamTimeout'))}
                >
                  {TIMEOUT_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="task-read-timeout" className="text-xs font-medium">
                    讀取逾時
                  </label>
                  {renderOverrideControl('recorder', 'readTimeout')}
                </div>
                <select
                  id="task-read-timeout"
                  disabled={isInherited('recorder', 'readTimeout')}
                  value={draft.recorder.readTimeout ?? globalSettings.recorder.readTimeout}
                  onChange={(e) => setField('recorder', 'readTimeout', Number(e.target.value))}
                  className="w-full rounded-md border px-2.5 py-1.5 text-sm"
                  style={getInputStyle(isInherited('recorder', 'readTimeout'))}
                >
                  {TIMEOUT_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="task-disconn-timeout" className="text-xs font-medium">
                    斷線重連逾時
                  </label>
                  {renderOverrideControl('recorder', 'disconnectionTimeout')}
                </div>
                <select
                  id="task-disconn-timeout"
                  disabled={isInherited('recorder', 'disconnectionTimeout')}
                  value={draft.recorder.disconnectionTimeout ?? globalSettings.recorder.disconnectionTimeout}
                  onChange={(e) => setField('recorder', 'disconnectionTimeout', Number(e.target.value))}
                  className="w-full rounded-md border px-2.5 py-1.5 text-sm"
                  style={getInputStyle(isInherited('recorder', 'disconnectionTimeout'))}
                >
                  {DISCONNECTION_TIMEOUT_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="task-buffer-size" className="text-xs font-medium">
                    寫入緩衝大小
                  </label>
                  {renderOverrideControl('recorder', 'bufferSize')}
                </div>
                <select
                  id="task-buffer-size"
                  disabled={isInherited('recorder', 'bufferSize')}
                  value={draft.recorder.bufferSize ?? globalSettings.recorder.bufferSize}
                  onChange={(e) => setField('recorder', 'bufferSize', Number(e.target.value))}
                  className="w-full rounded-md border px-2.5 py-1.5 text-sm"
                  style={getInputStyle(isInherited('recorder', 'bufferSize'))}
                >
                  {BUFFER_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="task-cover-strategy" className="text-xs font-medium">
                    封面儲存策略
                  </label>
                  {renderOverrideControl('recorder', 'coverSaveStrategy')}
                </div>
                <select
                  id="task-cover-strategy"
                  disabled={isInherited('recorder', 'coverSaveStrategy')}
                  value={draft.recorder.coverSaveStrategy ?? globalSettings.recorder.coverSaveStrategy}
                  onChange={(e) =>
                    setField('recorder', 'coverSaveStrategy', e.target.value as Settings['recorder']['coverSaveStrategy'])
                  }
                  className="w-full rounded-md border px-2.5 py-1.5 text-sm"
                  style={getInputStyle(isInherited('recorder', 'coverSaveStrategy'))}
                >
                  {COVER_SAVE_STRATEGY_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              {renderSwitchRow(
                'recorder',
                'saveCover',
                '儲存直播封面',
                draft.recorder.saveCover ?? globalSettings.recorder.saveCover
              )}
            </div>
          </fieldset>

          {/* 3. 彈幕覆寫 */}
          <fieldset className="space-y-2.5 rounded-lg border p-4" style={{ borderColor: 'var(--border-subtle)' }}>
            <legend className="px-1.5 text-sm font-semibold">彈幕錄製覆寫</legend>
            <div className="flex flex-col gap-2">
              {(
                [
                  ['recordGiftSend', '記錄禮物'],
                  ['recordFreeGifts', '記錄免費禮物'],
                  ['recordGuardBuy', '記錄上艦'],
                  ['recordSuperChat', '記錄醒目留言 (Super Chat)'],
                  ['danmuUname', '彈幕前顯示使用者名稱'],
                  ['saveRawDanmaku', '儲存原始彈幕 (JSON Lines)'],
                ] as const
              ).map(([key, label]) =>
                renderSwitchRow(
                  'danmaku',
                  key,
                  label,
                  draft.danmaku[key] ?? globalSettings.danmaku[key]
                )
              )}
            </div>
          </fieldset>

          {/* 4. 檔案後處理覆寫 */}
          <fieldset className="space-y-3 rounded-lg border p-4" style={{ borderColor: 'var(--border-subtle)' }}>
            <legend className="px-1.5 text-sm font-semibold">檔案後處理覆寫</legend>
            <div className="space-y-2.5">
              <div className="flex flex-col gap-2">
                {renderSwitchRow(
                  'postprocessing',
                  'remuxToMp4',
                  '自動轉封裝為 MP4',
                  draft.postprocessing.remuxToMp4 ?? globalSettings.postprocessing.remuxToMp4
                )}
                {renderSwitchRow(
                  'postprocessing',
                  'injectExtraMetadata',
                  '寫入額外中繼資料',
                  draft.postprocessing.injectExtraMetadata ??
                    globalSettings.postprocessing.injectExtraMetadata
                )}
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="task-delete-src" className="text-xs font-medium">
                    刪除來源檔策略
                  </label>
                  {renderOverrideControl('postprocessing', 'deleteSource')}
                </div>
                <select
                  id="task-delete-src"
                  disabled={isInherited('postprocessing', 'deleteSource')}
                  value={draft.postprocessing.deleteSource ?? globalSettings.postprocessing.deleteSource}
                  onChange={(e) =>
                    setField('postprocessing', 'deleteSource', e.target.value as Settings['postprocessing']['deleteSource'])
                  }
                  className="w-full rounded-md border px-2.5 py-1.5 text-sm"
                  style={getInputStyle(isInherited('postprocessing', 'deleteSource'))}
                >
                  {DELETE_STRATEGY_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </fieldset>

          {/* 5. 請求標頭與 Cookie 覆寫 */}
          <fieldset className="space-y-3 rounded-lg border p-4" style={{ borderColor: 'var(--border-subtle)' }}>
            <legend className="px-1.5 text-sm font-semibold">網路請求與 Cookie 覆寫</legend>
            <p className="text-xs" style={{ color: 'var(--warn)' }}>
              修改此區設定將重新連線該房間的彈幕接收器，若正在錄製可能短暫漏收數秒彈幕。
            </p>

            <div>
              <div className="mb-1 flex items-center justify-between gap-2">
                <label htmlFor="task-ua" className="text-xs font-medium">
                  User-Agent
                </label>
                {renderOverrideControl('header', 'userAgent')}
              </div>
              <input
                id="task-ua"
                type="text"
                disabled={isInherited('header', 'userAgent')}
                value={draft.header.userAgent ?? globalSettings.header.userAgent}
                onChange={(e) => setField('header', 'userAgent', e.target.value)}
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                className="font-mono-num w-full rounded-md border px-3 py-1.5 text-xs"
                style={getInputStyle(isInherited('header', 'userAgent'))}
              />
            </div>

            <div>
              <div className="mb-1 flex items-center justify-between gap-2">
                <label htmlFor="task-cookie" className="text-xs font-medium">
                  Cookie
                </label>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={testingCookie}
                    onClick={handleTestCookie}
                    className="inline-flex items-center gap-1 rounded border px-2 py-0.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
                    style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
                  >
                    <ShieldCheck aria-hidden="true" className="h-3.5 w-3.5" />
                    {testingCookie ? '驗證中...' : '驗證 Cookie'}
                  </button>
                  {renderOverrideControl('header', 'cookie')}
                </div>
              </div>
              <textarea
                id="task-cookie"
                rows={3}
                disabled={isInherited('header', 'cookie')}
                value={draft.header.cookie ?? globalSettings.header.cookie}
                onChange={(e) => setField('header', 'cookie', e.target.value)}
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                className="font-mono-num w-full rounded-md border px-3 py-1.5 text-xs"
                style={getInputStyle(isInherited('header', 'cookie'))}
              />
            </div>
          </fieldset>
        </form>
      )}
    </Modal>
  );
}
