import { useCallback, useEffect, useState, type FormEvent } from 'react';
import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  FolderCheck,
  FolderOutput,
  Globe,
  HardDrive,
  KeyRound,
  MessageSquare,
  RefreshCw,
  RotateCcw,
  Save,
  ScrollText,
  ShieldCheck,
  Video,
  Webhook,
  Wrench,
} from 'lucide-react';
import { api } from '../api/client';
import { NotificationSettingsPanel } from '../components/settings/NotificationSettingsPanel';
import { WebhookSettingsPanel } from '../components/settings/WebhookSettingsPanel';
import { useToast } from '../context/ToastContext';
import {
  BUFFER_OPTIONS,
  CONSOLE_LOG_LEVEL_OPTIONS,
  COVER_SAVE_STRATEGY_OPTIONS,
  DELETE_STRATEGY_OPTIONS,
  DISCONNECTION_TIMEOUT_OPTIONS,
  PATH_TEMPLATE_DEFAULT,
  PATH_TEMPLATE_PATTERN,
  PATH_TEMPLATE_VARIABLES,
  QUALITY_OPTIONS,
  RECORDING_MODE_OPTIONS,
  SPACE_CHECK_INTERVAL_OPTIONS,
  SPACE_THRESHOLD_OPTIONS,
  STREAM_FORMAT_OPTIONS,
  TIMEOUT_OPTIONS,
} from '../lib/constants';
import { formatBytes, formatDuration } from '../lib/format';
import type { CookieStatus, Settings, WebhookSettings } from '../types/api';

type CategoryKey =
  | 'output'
  | 'recorder'
  | 'danmaku'
  | 'postprocessing'
  | 'space'
  | 'biliApi'
  | 'header'
  | 'logging'
  | 'notifications'
  | 'webhooks';

const CATEGORIES: ReadonlyArray<{
  key: CategoryKey;
  label: string;
  desc: string;
  icon: typeof FolderOutput;
}> = [
  { key: 'output', label: '檔案輸出', desc: '輸出目錄、路徑範本與自動分段上限', icon: FolderOutput },
  { key: 'recorder', label: '錄製參數', desc: '串流格式、畫質、逾時與封面儲存', icon: Video },
  { key: 'danmaku', label: '彈幕設定', desc: '禮物、上艦、SC 與原始彈幕紀錄', icon: MessageSquare },
  { key: 'postprocessing', label: '檔案處理', desc: 'MP4 轉封裝、中繼資料與刪除策略', icon: Wrench },
  { key: 'space', label: '硬碟空間', desc: '空間檢查週期、門檻與自動回收', icon: HardDrive },
  { key: 'biliApi', label: 'BILI API', desc: 'Bilibili API 節點清單', icon: Globe },
  { key: 'header', label: '網路請求 / Cookie', desc: 'User-Agent 與登入憑證驗證', icon: KeyRound },
  { key: 'logging', label: '日誌設定', desc: '日誌目錄、輸出等級與保留份數', icon: ScrollText },
  { key: 'notifications', label: '推播通知', desc: 'Email、Telegram、Bark 等 6 種管道', icon: Bell },
  { key: 'webhooks', label: 'Webhook', desc: 'HTTP 事件回呼端點管理', icon: Webhook },
];

function parseUrlLines(text: string): string[] {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
}

export function SettingsPage() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [activeCat, setActiveCat] = useState<CategoryKey>('output');
  const [loading, setLoading] = useState(true);
  const [savingKey, setSavingKey] = useState<string | null>(null);
  const [validatingDir, setValidatingDir] = useState<'outDir' | 'logDir' | null>(null);
  const [validatingCookie, setValidatingCookie] = useState(false);
  const [cookieStatus, setCookieStatus] = useState<CookieStatus | null>(null);
  const [cookieStatusLoading, setCookieStatusLoading] = useState(false);
  const [pathError, setPathError] = useState('');
  const [apiUrlsText, setApiUrlsText] = useState({
    baseApiUrls: '',
    baseLiveApiUrls: '',
    basePlayInfoApiUrls: '',
  });
  const { notify } = useToast();

  const loadSettings = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.getSettings();
      setSettings(data);
      setApiUrlsText({
        baseApiUrls: (data.biliApi?.baseApiUrls ?? []).join('\n'),
        baseLiveApiUrls: (data.biliApi?.baseLiveApiUrls ?? []).join('\n'),
        basePlayInfoApiUrls: (data.biliApi?.basePlayInfoApiUrls ?? []).join('\n'),
      });
    } catch (err) {
      notify(err instanceof Error ? err.message : '無法讀取系統設定', 'error');
    } finally {
      setLoading(false);
    }
  }, [notify]);

  const loadCookieStatus = useCallback(async () => {
    setCookieStatusLoading(true);
    try {
      const status = await api.getCookieStatus();
      setCookieStatus(status);
    } catch {
      // keep existing status on transient error
    } finally {
      setCookieStatusLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  useEffect(() => {
    if (activeCat === 'header') {
      void loadCookieStatus();
    }
  }, [activeCat, loadCookieStatus]);

  const saveSection = async (sectionKey: string, value: unknown, successMsg?: string) => {
    setSavingKey(sectionKey);
    try {
      const updated = await api.patchSettings({ [sectionKey]: value });
      setSettings((prev) => (prev ? { ...prev, ...updated } : prev));
      notify(successMsg ?? '設定已儲存並套用', 'success');
      if (sectionKey === 'header') {
        void loadCookieStatus();
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : '儲存設定失敗', 'error');
    } finally {
      setSavingKey(null);
    }
  };

  const handleValidateDir = async (kind: 'outDir' | 'logDir', path: string) => {
    const trimmed = path.trim();
    if (!trimmed) {
      notify('請先輸入目錄路徑', 'warning');
      return;
    }
    setValidatingDir(kind);
    try {
      const res = await api.validateDir(trimmed);
      if (res.code === 0) {
        notify(`目錄驗證通過，具備讀寫權限：${trimmed}`, 'success');
      } else if (res.code === 20) {
        notify('驗證失敗：路徑不是有效的目錄或不存在。', 'error');
      } else if (res.code === 13) {
        notify('驗證失敗：程式對此目錄沒有讀寫權限。', 'error');
      } else {
        notify(`目錄驗證失敗：${res.message || res.code}`, 'error');
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : '目錄驗證請求失敗', 'error');
    } finally {
      setValidatingDir(null);
    }
  };

  const handleValidateCookie = async (cookie: string) => {
    setValidatingCookie(true);
    try {
      const res = await api.validateCookie(cookie);
      if (res.code === 0) {
        notify(
          `Cookie 驗證成功（UID: ${res.data?.mid ?? '—'}，帳號：${res.data?.uname ?? '—'}）`,
          'success'
        );
      } else {
        notify(`Cookie 無效或已過期：${res.message || res.code}`, 'error');
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Cookie 驗證失敗', 'error');
    } finally {
      setValidatingCookie(false);
    }
  };

  const inputStyle = {
    background: 'var(--bg-subtle)',
    borderColor: 'var(--border-strong)',
    color: 'var(--text-primary)',
  };

  const activeMeta = CATEGORIES.find((c) => c.key === activeCat)!;

  if (loading || !settings) {
    return (
      <div
        className="rounded-xl border py-16 text-center text-sm"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
      >
        正在載入系統設定...
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-6xl">
      <div className="mb-4">
        <h1 className="text-lg font-bold tracking-tight">系統設定</h1>
        <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
          全域預設設定；各房間另可於盯台頁開啟「單房覆寫設定」單獨調整
        </p>
      </div>

      <div className="grid gap-4 lg:grid-cols-[15rem_1fr]">
        {/* Category Sidebar */}
        <nav aria-label="設定分類">
          <ul
            className="m-0 flex list-none gap-1 overflow-x-auto rounded-xl border p-2 lg:flex-col"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            {CATEGORIES.map((cat) => {
              const Icon = cat.icon;
              const active = activeCat === cat.key;
              return (
                <li key={cat.key} className="shrink-0">
                  <button
                    type="button"
                    aria-current={active ? 'page' : undefined}
                    onClick={() => setActiveCat(cat.key)}
                    className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs font-medium transition-colors sm:text-sm"
                    style={{
                      background: active ? 'var(--accent-soft)' : 'transparent',
                      color: active ? 'var(--accent)' : 'var(--text-secondary)',
                    }}
                  >
                    <Icon aria-hidden="true" className="h-4 w-4 shrink-0" />
                    <span className="whitespace-nowrap">{cat.label}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </nav>

        {/* Active Panel */}
        <section
          className="rounded-xl border p-5"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="mb-5 border-b pb-3" style={{ borderColor: 'var(--border-subtle)' }}>
            <h2 className="text-base font-bold tracking-tight">{activeMeta.label}</h2>
            <p className="mt-0.5 text-xs" style={{ color: 'var(--text-muted)' }}>
              {activeMeta.desc}
            </p>
          </div>

          {/* 1. Output */}
          {activeCat === 'output' && (
            <form
              onSubmit={(e: FormEvent) => {
                e.preventDefault();
                if (!PATH_TEMPLATE_PATTERN.test(settings.output.pathTemplate)) {
                  setPathError('路徑範本格式無效，請確認變數名稱與路徑字元是否合法。');
                  return;
                }
                setPathError('');
                void saveSection('output', settings.output, '檔案輸出設定已儲存');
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
                  value={settings.output.outDir}
                  onChange={(e) =>
                    setSettings({ ...settings, output: { ...settings.output, outDir: e.target.value } })
                  }
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  className="font-mono-num w-full rounded-md border px-3 py-2 text-xs"
                  style={inputStyle}
                />
                <div className="mt-2">
                  <button
                    type="button"
                    disabled={validatingDir === 'outDir'}
                    onClick={() => handleValidateDir('outDir', settings.output.outDir)}
                    className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] disabled:opacity-50"
                    style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
                  >
                    <FolderCheck aria-hidden="true" className="h-3.5 w-3.5" />
                    {validatingDir === 'outDir' ? '驗證中...' : '驗證目錄權限'}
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
                  value={settings.output.pathTemplate}
                  onChange={(e) => {
                    setSettings({
                      ...settings,
                      output: { ...settings.output, pathTemplate: e.target.value },
                    });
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
                      setSettings({
                        ...settings,
                        output: { ...settings.output, pathTemplate: PATH_TEMPLATE_DEFAULT },
                      });
                      setPathError('');
                    }}
                    className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)]"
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
                        setSettings({
                          ...settings,
                          output: {
                            ...settings.output,
                            pathTemplate: `${settings.output.pathTemplate}{${v.name}}`,
                          },
                        })
                      }
                      className="font-mono-num rounded border px-1.5 py-0.5 text-xs hover:bg-[var(--bg-hover)]"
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
                    value={settings.output.filesizeLimit}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        output: {
                          ...settings.output,
                          filesizeLimit: Math.max(0, Number(e.target.value) || 0),
                        },
                      })
                    }
                    className="font-mono-num w-full rounded-md border px-3 py-2 text-sm"
                    style={inputStyle}
                  />
                  <p className="mt-1 text-xs" style={{ color: 'var(--text-muted)' }}>
                    目前設定：{settings.output.filesizeLimit > 0 ? formatBytes(settings.output.filesizeLimit, 2) : '不限制'}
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
                    value={settings.output.durationLimit}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        output: {
                          ...settings.output,
                          durationLimit: Math.max(0, Number(e.target.value) || 0),
                        },
                      })
                    }
                    className="font-mono-num w-full rounded-md border px-3 py-2 text-sm"
                    style={inputStyle}
                  />
                  <p className="mt-1 text-xs" style={{ color: 'var(--text-muted)' }}>
                    目前設定：{settings.output.durationLimit > 0 ? formatDuration(settings.output.durationLimit) : '不限制'}
                  </p>
                </div>
              </div>

              <div className="flex justify-end pt-2">
                <button
                  type="submit"
                  disabled={savingKey === 'output'}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
                  style={{ background: 'var(--accent-strong)' }}
                >
                  <Save aria-hidden="true" className="h-4 w-4" />
                  {savingKey === 'output' ? '儲存中...' : '儲存檔案輸出設定'}
                </button>
              </div>
            </form>
          )}

          {/* 2. Recorder */}
          {activeCat === 'recorder' && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void saveSection('recorder', settings.recorder, '錄製設定已儲存');
              }}
              className="space-y-4"
            >
              <div className="space-y-2.5">
                <div
                  className="flex flex-col gap-2 rounded-lg border px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
                >
                  <label htmlFor="set-stream-fmt" className="text-sm font-medium">
                    預設串流格式
                  </label>
                  <select
                    id="set-stream-fmt"
                    value={settings.recorder.streamFormat}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        recorder: {
                          ...settings.recorder,
                          streamFormat: e.target.value as Settings['recorder']['streamFormat'],
                        },
                      })
                    }
                    className="w-full rounded-md border px-3 py-1.5 text-sm sm:w-64"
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
                  className="flex flex-col gap-2 rounded-lg border px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
                >
                  <label htmlFor="set-rec-mode" className="text-sm font-medium">
                    錄製模式
                  </label>
                  <select
                    id="set-rec-mode"
                    value={settings.recorder.recordingMode}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        recorder: {
                          ...settings.recorder,
                          recordingMode: e.target.value as Settings['recorder']['recordingMode'],
                        },
                      })
                    }
                    className="w-full rounded-md border px-3 py-1.5 text-sm sm:w-64"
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
                  className="flex flex-col gap-2 rounded-lg border px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
                >
                  <label htmlFor="set-quality" className="text-sm font-medium">
                    優先畫質
                  </label>
                  <select
                    id="set-quality"
                    value={settings.recorder.qualityNumber}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        recorder: {
                          ...settings.recorder,
                          qualityNumber: Number(e.target.value) as Settings['recorder']['qualityNumber'],
                        },
                      })
                    }
                    className="w-full rounded-md border px-3 py-1.5 text-sm sm:w-64"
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
                  className="flex flex-col gap-2 rounded-lg border px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
                >
                  <label htmlFor="set-fmp4-to" className="text-sm font-medium">
                    fMP4 串流逾時
                  </label>
                  <select
                    id="set-fmp4-to"
                    value={settings.recorder.fmp4StreamTimeout}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        recorder: { ...settings.recorder, fmp4StreamTimeout: Number(e.target.value) },
                      })
                    }
                    className="w-full rounded-md border px-3 py-1.5 text-sm sm:w-64"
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
                  className="flex flex-col gap-2 rounded-lg border px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
                >
                  <label htmlFor="set-read-to" className="text-sm font-medium">
                    讀取串流逾時
                  </label>
                  <select
                    id="set-read-to"
                    value={settings.recorder.readTimeout}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        recorder: { ...settings.recorder, readTimeout: Number(e.target.value) },
                      })
                    }
                    className="w-full rounded-md border px-3 py-1.5 text-sm sm:w-64"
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
                  className="flex flex-col gap-2 rounded-lg border px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
                >
                  <label htmlFor="set-disconn-to" className="text-sm font-medium">
                    斷線重連等待上限
                  </label>
                  <select
                    id="set-disconn-to"
                    value={settings.recorder.disconnectionTimeout}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        recorder: {
                          ...settings.recorder,
                          disconnectionTimeout: Number(e.target.value),
                        },
                      })
                    }
                    className="w-full rounded-md border px-3 py-1.5 text-sm sm:w-64"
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
                  className="flex flex-col gap-2 rounded-lg border px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
                >
                  <label htmlFor="set-buffer" className="text-sm font-medium">
                    磁碟寫入緩衝大小
                  </label>
                  <select
                    id="set-buffer"
                    value={settings.recorder.bufferSize}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        recorder: { ...settings.recorder, bufferSize: Number(e.target.value) },
                      })
                    }
                    className="w-full rounded-md border px-3 py-1.5 text-sm sm:w-64"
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
                  className="flex flex-col gap-2 rounded-lg border px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
                >
                  <label htmlFor="set-cover-strat" className="text-sm font-medium">
                    封面儲存策略
                  </label>
                  <select
                    id="set-cover-strat"
                    value={settings.recorder.coverSaveStrategy}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        recorder: {
                          ...settings.recorder,
                          coverSaveStrategy: e.target.value as Settings['recorder']['coverSaveStrategy'],
                        },
                      })
                    }
                    className="w-full rounded-md border px-3 py-1.5 text-sm sm:w-64"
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
                  className="flex items-center justify-between gap-4 rounded-lg border px-4 py-3"
                  style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
                >
                  <span className="text-sm font-medium">同時下載並儲存封面</span>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={settings.recorder.saveCover}
                    aria-label="同時下載並儲存封面"
                    onClick={() =>
                      setSettings({
                        ...settings,
                        recorder: { ...settings.recorder, saveCover: !settings.recorder.saveCover },
                      })
                    }
                    className="app-switch shrink-0"
                  >
                    <span className="app-switch-thumb" />
                  </button>
                </div>
              </div>

              <div className="flex justify-end pt-2">
                <button
                  type="submit"
                  disabled={savingKey === 'recorder'}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
                  style={{ background: 'var(--accent-strong)' }}
                >
                  <Save aria-hidden="true" className="h-4 w-4" />
                  {savingKey === 'recorder' ? '儲存中...' : '儲存錄製設定'}
                </button>
              </div>
            </form>
          )}

          {/* 3. Danmaku */}
          {activeCat === 'danmaku' && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void saveSection('danmaku', settings.danmaku, '彈幕設定已儲存');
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
                    className="flex items-center justify-between gap-3 rounded-lg border p-3.5"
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
                      aria-checked={settings.danmaku[key]}
                      aria-label={title}
                      onClick={() =>
                        setSettings({
                          ...settings,
                          danmaku: { ...settings.danmaku, [key]: !settings.danmaku[key] },
                        })
                      }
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
                  disabled={savingKey === 'danmaku'}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
                  style={{ background: 'var(--accent-strong)' }}
                >
                  <Save aria-hidden="true" className="h-4 w-4" />
                  {savingKey === 'danmaku' ? '儲存中...' : '儲存彈幕設定'}
                </button>
              </div>
            </form>
          )}

          {/* 4. Postprocessing */}
          {activeCat === 'postprocessing' && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void saveSection('postprocessing', settings.postprocessing, '檔案處理設定已儲存');
              }}
              className="space-y-4"
            >
              <div className="flex flex-col gap-2.5">
                <div
                  className="flex items-center justify-between gap-3 rounded-lg border p-3.5"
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
                    aria-checked={settings.postprocessing.remuxToMp4}
                    aria-label="錄製完成後自動轉封裝為 MP4"
                    onClick={() =>
                      setSettings({
                        ...settings,
                        postprocessing: {
                          ...settings.postprocessing,
                          remuxToMp4: !settings.postprocessing.remuxToMp4,
                        },
                      })
                    }
                    className="app-switch shrink-0"
                  >
                    <span className="app-switch-thumb" />
                  </button>
                </div>

                <div
                  className="flex items-center justify-between gap-3 rounded-lg border p-3.5"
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
                    aria-checked={settings.postprocessing.injectExtraMetadata}
                    aria-label="寫入額外中繼資料與關鍵影格索引"
                    onClick={() =>
                      setSettings({
                        ...settings,
                        postprocessing: {
                          ...settings.postprocessing,
                          injectExtraMetadata: !settings.postprocessing.injectExtraMetadata,
                        },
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
                  value={settings.postprocessing.deleteSource}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      postprocessing: {
                        ...settings.postprocessing,
                        deleteSource: e.target.value as Settings['postprocessing']['deleteSource'],
                      },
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
                  disabled={savingKey === 'postprocessing'}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
                  style={{ background: 'var(--accent-strong)' }}
                >
                  <Save aria-hidden="true" className="h-4 w-4" />
                  {savingKey === 'postprocessing' ? '儲存中...' : '儲存檔案處理設定'}
                </button>
              </div>
            </form>
          )}

          {/* 5. Disk Space */}
          {activeCat === 'space' && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void saveSection('space', settings.space, '硬碟空間設定已儲存');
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
                    value={settings.space.checkInterval}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        space: { ...settings.space, checkInterval: Number(e.target.value) },
                      })
                    }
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
                    value={settings.space.spaceThreshold}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        space: { ...settings.space, spaceThreshold: Number(e.target.value) },
                      })
                    }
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
                  aria-checked={settings.space.recycleRecords}
                  aria-label="空間不足時自動刪除最舊的錄影檔案"
                  onClick={() =>
                    setSettings({
                      ...settings,
                      space: { ...settings.space, recycleRecords: !settings.space.recycleRecords },
                    })
                  }
                  className="app-switch shrink-0"
                >
                  <span className="app-switch-thumb" />
                </button>
              </div>

              <div className="flex justify-end pt-2">
                <button
                  type="submit"
                  disabled={savingKey === 'space'}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
                  style={{ background: 'var(--accent-strong)' }}
                >
                  <Save aria-hidden="true" className="h-4 w-4" />
                  {savingKey === 'space' ? '儲存中...' : '儲存硬碟空間設定'}
                </button>
              </div>
            </form>
          )}

          {/* 6. BILI API */}
          {activeCat === 'biliApi' && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const payload = {
                  baseApiUrls: parseUrlLines(apiUrlsText.baseApiUrls),
                  baseLiveApiUrls: parseUrlLines(apiUrlsText.baseLiveApiUrls),
                  basePlayInfoApiUrls: parseUrlLines(apiUrlsText.basePlayInfoApiUrls),
                };
                if (
                  payload.baseApiUrls.length === 0 ||
                  payload.baseLiveApiUrls.length === 0 ||
                  payload.basePlayInfoApiUrls.length === 0
                ) {
                  notify('每個 API 類別至少需填寫一個有效網址', 'warning');
                  return;
                }
                void saveSection('biliApi', payload, 'BILI API 位址設定已儲存');
              }}
              className="space-y-4"
            >
              <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                每行填寫一個完整網址（例如 https://api.bilibili.com），多筆時將自動輪替備援。
              </p>

              {(
                [
                  ['baseApiUrls', '主站 API 位址 (baseApiUrls)', 'https://api.bilibili.com'],
                  ['baseLiveApiUrls', '直播 API 位址 (baseLiveApiUrls)', 'https://api.live.bilibili.com'],
                  ['basePlayInfoApiUrls', '串流播放資訊 API 位址 (basePlayInfoApiUrls)', 'https://api.live.bilibili.com'],
                ] as const
              ).map(([field, label, placeholder]) => (
                <div key={field}>
                  <label htmlFor={`set-${field}`} className="mb-1 block text-xs font-medium">
                    {label}
                  </label>
                  <textarea
                    id={`set-${field}`}
                    rows={3}
                    value={apiUrlsText[field]}
                    onChange={(e) => setApiUrlsText((prev) => ({ ...prev, [field]: e.target.value }))}
                    placeholder={placeholder}
                    autoCapitalize="none"
                    autoCorrect="off"
                    spellCheck={false}
                    className="font-mono-num w-full rounded-md border px-3 py-2 text-xs"
                    style={inputStyle}
                  />
                </div>
              ))}

              <div className="flex justify-end pt-2">
                <button
                  type="submit"
                  disabled={savingKey === 'biliApi'}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
                  style={{ background: 'var(--accent-strong)' }}
                >
                  <Save aria-hidden="true" className="h-4 w-4" />
                  {savingKey === 'biliApi' ? '儲存中...' : '儲存 BILI API 設定'}
                </button>
              </div>
            </form>
          )}

          {/* 7. Header / Cookie */}
          {activeCat === 'header' && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void saveSection(
                  'header',
                  {
                    userAgent: settings.header.userAgent.trim(),
                    cookie: settings.header.cookie.trim(),
                  },
                  '網路請求與 Cookie 設定已儲存'
                );
              }}
              className="space-y-4"
            >
              {(() => {
                const st = cookieStatus;
                let badgeBg = 'var(--bg-subtle)';
                let badgeBorder = 'var(--border-subtle)';
                let badgeColor = 'var(--text-secondary)';
                let badgeTitle = '正在讀取憑證狀態...';
                let isDanger = false;

                if (st) {
                  const isExpired = st.remaining_days !== null && st.remaining_days <= 0;
                  if (isExpired || st.login_status === 'invalid') {
                    badgeBg = 'var(--danger-soft)';
                    badgeBorder = 'var(--danger)';
                    badgeColor = 'var(--danger)';
                    isDanger = true;
                    badgeTitle =
                      isExpired && st.login_status === 'invalid'
                        ? '憑證已過期且登入失效'
                        : st.login_status === 'invalid'
                          ? '登入憑證已失效'
                          : '登入憑證已過期';
                  } else if (!st.has_cookie || st.remaining_days === null) {
                    badgeBg = 'var(--bg-subtle)';
                    badgeBorder = 'var(--border-subtle)';
                    badgeColor = 'var(--text-secondary)';
                    badgeTitle = !st.has_cookie
                      ? '尚未設定 Cookie'
                      : '已設定 Cookie（尚無法解析到期時間）';
                  } else if (st.remaining_days > 0 && st.remaining_days <= 7) {
                    badgeBg = 'var(--warn-soft)';
                    badgeBorder = 'var(--warn)';
                    badgeColor = 'var(--warn)';
                    badgeTitle = '憑證即將過期，建議盡早更新';
                  } else {
                    badgeBg = 'var(--ok-soft)';
                    badgeBorder = 'var(--ok)';
                    badgeColor = 'var(--ok)';
                    if (st.login_status === 'valid') {
                      badgeTitle = '憑證正常（登入狀態正常）';
                    } else if (st.login_status === 'error') {
                      badgeTitle = '憑證有效（上次連線檢查異常）';
                    } else {
                      badgeTitle = '憑證有效（待背景驗證）';
                    }
                  }
                }

                return (
                  <div
                    className="rounded-lg border px-3.5 py-3 text-xs"
                    style={{
                      borderColor: badgeBorder,
                      background: badgeBg,
                    }}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2 font-semibold" style={{ color: badgeColor }}>
                        {isDanger ? (
                          <AlertTriangle aria-hidden="true" className="h-4 w-4 shrink-0" />
                        ) : (
                          <ShieldCheck aria-hidden="true" className="h-4 w-4 shrink-0" />
                        )}
                        <span>B 站憑證健康狀態：{badgeTitle}</span>
                      </div>
                      <button
                        type="button"
                        disabled={cookieStatusLoading}
                        onClick={() => void loadCookieStatus()}
                        className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-md border px-2.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50"
                        style={{
                          borderColor: 'var(--border-strong)',
                          background: 'var(--bg-surface)',
                          color: 'var(--text-primary)',
                        }}
                      >
                        <RefreshCw
                          aria-hidden="true"
                          className={`h-3 w-3 ${cookieStatusLoading ? 'animate-spin' : ''}`}
                        />
                        重新檢查狀態
                      </button>
                    </div>
                    {st && (
                      <div
                        className="font-mono-num mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs"
                        style={{ color: 'var(--text-secondary)' }}
                      >
                        <span>
                          到期時間：
                          <strong style={{ color: 'var(--text-primary)' }}>
                            {st.expiry_at ?? '無法解析'}
                          </strong>
                        </span>
                        <span>
                          剩餘天數：
                          <strong style={{ color: badgeColor }}>
                            {st.remaining_days !== null ? `${st.remaining_days} 天` : '—'}
                          </strong>
                        </span>
                        <span>
                          上次檢查：
                          <strong style={{ color: 'var(--text-primary)' }}>
                            {st.last_checked_at ?? '尚未檢查'}
                          </strong>
                        </span>
                      </div>
                    )}
                  </div>
                );
              })()}

              <div
                className="rounded-lg border px-3.5 py-2.5 text-xs"
                style={{
                  borderColor: 'var(--warn)',
                  background: 'var(--warn-soft)',
                  color: 'var(--warn)',
                }}
              >
                提醒：修改 User-Agent 或 Cookie 後，所有房間的彈幕連線將重新建立；正在錄製中的房間可能短暫漏收數秒彈幕。
              </div>

              <div>
                <label htmlFor="set-ua" className="mb-1 block text-xs font-medium">
                  User-Agent
                </label>
                <input
                  id="set-ua"
                  type="text"
                  value={settings.header.userAgent}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      header: { ...settings.header, userAgent: e.target.value },
                    })
                  }
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  className="font-mono-num w-full rounded-md border px-3 py-2 text-xs"
                  style={inputStyle}
                />
              </div>

              <div>
                <label htmlFor="set-cookie" className="mb-1 block text-xs font-medium">
                  Bilibili Cookie
                </label>
                <textarea
                  id="set-cookie"
                  rows={5}
                  value={settings.header.cookie}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      header: { ...settings.header, cookie: e.target.value },
                    })
                  }
                  placeholder="貼上完整 Cookie（包含 SESSDATA 等欄位，用以取得原畫／4K 串流與完整彈幕）"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  className="font-mono-num w-full rounded-md border px-3 py-2 text-xs"
                  style={inputStyle}
                />
                <div className="mt-2">
                  <button
                    type="button"
                    disabled={validatingCookie}
                    onClick={() => handleValidateCookie(settings.header.cookie)}
                    className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] disabled:opacity-50"
                    style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
                  >
                    <ShieldCheck aria-hidden="true" className="h-3.5 w-3.5" />
                    {validatingCookie ? '驗證中...' : '驗證 Cookie 有效性'}
                  </button>
                </div>
              </div>

              <div className="flex justify-end pt-2">
                <button
                  type="submit"
                  disabled={savingKey === 'header'}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
                  style={{ background: 'var(--accent-strong)' }}
                >
                  <CheckCircle2 aria-hidden="true" className="h-4 w-4" />
                  {savingKey === 'header' ? '儲存中...' : '儲存網路請求設定'}
                </button>
              </div>
            </form>
          )}

          {/* 8. Logging */}
          {activeCat === 'logging' && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void saveSection('logging', settings.logging, '日誌設定已儲存');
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
                  value={settings.logging.logDir}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      logging: { ...settings.logging, logDir: e.target.value },
                    })
                  }
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  className="font-mono-num w-full rounded-md border px-3 py-2 text-xs"
                  style={inputStyle}
                />
                <div className="mt-2">
                  <button
                    type="button"
                    disabled={validatingDir === 'logDir'}
                    onClick={() => handleValidateDir('logDir', settings.logging.logDir)}
                    className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] disabled:opacity-50"
                    style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
                  >
                    <FolderCheck aria-hidden="true" className="h-3.5 w-3.5" />
                    {validatingDir === 'logDir' ? '驗證中...' : '驗證目錄權限'}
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
                    value={settings.logging.consoleLogLevel}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        logging: {
                          ...settings.logging,
                          consoleLogLevel: e.target.value as Settings['logging']['consoleLogLevel'],
                        },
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
                    value={settings.logging.backupCount}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        logging: {
                          ...settings.logging,
                          backupCount: Math.max(0, Math.min(90, Number(e.target.value) || 0)),
                        },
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
                  disabled={savingKey === 'logging'}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
                  style={{ background: 'var(--accent-strong)' }}
                >
                  <Save aria-hidden="true" className="h-4 w-4" />
                  {savingKey === 'logging' ? '儲存中...' : '儲存日誌設定'}
                </button>
              </div>
            </form>
          )}

          {/* 9. Notifications */}
          {activeCat === 'notifications' && (
            <NotificationSettingsPanel
              settings={settings}
              savingKey={savingKey}
              onSaveSection={(key, payload) => saveSection(key, payload, '通知管道設定已儲存')}
            />
          )}

          {/* 10. Webhooks */}
          {activeCat === 'webhooks' && (
            <WebhookSettingsPanel
              webhooks={settings.webhooks ?? []}
              saving={savingKey === 'webhooks'}
              onSaveWebhooks={(nextList: WebhookSettings[]) =>
                saveSection('webhooks', nextList, 'Webhook 清單已更新')
              }
            />
          )}
        </section>
      </div>
    </div>
  );
}
