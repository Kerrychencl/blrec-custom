import { useCallback, useEffect, useState } from 'react';
import {
  Bell, FolderOutput, Globe, HardDrive, KeyRound,
  MessageSquare, ScrollText, Video, Webhook, Wrench,
} from 'lucide-react';
import { api } from '../api/client';
import { DanmakuSettingsPanel, PostprocessingSettingsPanel } from '../components/settings/DanmakuAndPostprocessPanel';
import { LoggingSettingsPanel } from '../components/settings/LoggingSettingsPanel';
import { BiliApiSettingsPanel, HeaderSettingsPanel } from '../components/settings/NetworkAndHeaderPanel';
import { NotificationSettingsPanel } from '../components/settings/NotificationSettingsPanel';
import { OutputSettingsPanel } from '../components/settings/OutputSettingsPanel';
import { RecorderSettingsPanel } from '../components/settings/RecorderSettingsPanel';
import { SpaceSettingsPanel } from '../components/settings/SpaceSettingsPanel';
import { WebhookSettingsPanel } from '../components/settings/WebhookSettingsPanel';
import { useToast } from '../context/ToastContext';
import type { CookieStatus, Settings, WebhookSettings } from '../types/api';

type CategoryKey =
  | 'output' | 'recorder' | 'danmaku' | 'postprocessing' | 'space'
  | 'biliApi' | 'header' | 'logging' | 'notifications' | 'webhooks';

const CATEGORIES: ReadonlyArray<{ key: CategoryKey; label: string; desc: string; icon: typeof FolderOutput }> = [
  { key: 'output', label: '檔案輸出', desc: '輸出目錄、路徑範本、自動分段與 MPV 播放器路徑', icon: FolderOutput },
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

export function SettingsPage() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [activeCat, setActiveCat] = useState<CategoryKey>('output');
  const [loading, setLoading] = useState(true);
  const [savingKey, setSavingKey] = useState<string | null>(null);
  const [validatingDir, setValidatingDir] = useState<'outDir' | 'logDir' | null>(null);
  const [validatingCookie, setValidatingCookie] = useState(false);
  const [cookieStatus, setCookieStatus] = useState<CookieStatus | null>(null);
  const [cookieStatusLoading, setCookieStatusLoading] = useState(false);
  const [mpvInfo, setMpvInfo] = useState<{
    resolved: string;
    source: 'setting' | 'env' | 'path' | 'none';
  } | null>(null);
  const { notify } = useToast();

  const loadMpvStatus = useCallback(async () => {
    try {
      const res = await api.getInspectorDefaults();
      setMpvInfo({
        resolved: res.mpv_resolved || '',
        source: res.mpv_source || 'none',
      });
    } catch {
      // keep existing status on transient error
    }
  }, []);

  const loadSettings = useCallback(async () => {
    setLoading(true);
    try {
      setSettings(await api.getSettings());
    } catch (err) {
      notify(err instanceof Error ? err.message : '無法讀取系統設定', 'error');
    } finally {
      setLoading(false);
    }
  }, [notify]);

  const loadCookieStatus = useCallback(async () => {
    setCookieStatusLoading(true);
    try {
      setCookieStatus(await api.getCookieStatus());
    } catch {
      // keep existing status on transient error
    } finally {
      setCookieStatusLoading(false);
    }
  }, []);

  useEffect(() => { void loadSettings(); }, [loadSettings]);
  useEffect(() => { if (activeCat === 'output') void loadMpvStatus(); }, [activeCat, loadMpvStatus]);
  useEffect(() => { if (activeCat === 'header') void loadCookieStatus(); }, [activeCat, loadCookieStatus]);

  const saveSection = async (sectionKey: string, value: unknown, successMsg?: string) => {
    setSavingKey(sectionKey);
    try {
      const updated = await api.patchSettings({ [sectionKey]: value });
      setSettings((prev) => (prev ? { ...prev, ...updated } : prev));
      notify(successMsg ?? '設定已儲存並套用', 'success');
      if (sectionKey === 'output') void loadMpvStatus();
      if (sectionKey === 'header') void loadCookieStatus();
    } catch (err) {
      notify(err instanceof Error ? err.message : '儲存設定失敗', 'error');
    } finally {
      setSavingKey(null);
    }
  };

  const handleValidateDir = async (kind: 'outDir' | 'logDir', path: string) => {
    const trimmed = path.trim();
    if (!trimmed) { notify('請先輸入目錄路徑', 'warning'); return; }
    setValidatingDir(kind);
    try {
      const res = await api.validateDir(trimmed);
      if (res.code === 0) notify(`目錄驗證通過，具備讀寫權限：${trimmed}`, 'success');
      else if (res.code === 20) notify('驗證失敗：路徑不是有效的目錄或不存在。', 'error');
      else if (res.code === 13) notify('驗證失敗：程式對此目錄沒有讀寫權限。', 'error');
      else notify(`目錄驗證失敗：${res.message || res.code}`, 'error');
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
        notify(`Cookie 驗證成功（UID: ${res.data?.mid ?? '—'}，帳號：${res.data?.uname ?? '—'}）`, 'success');
      } else {
        notify(`Cookie 無效或已過期：${res.message || res.code}`, 'error');
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Cookie 驗證失敗', 'error');
    } finally {
      setValidatingCookie(false);
    }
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

      <div className="grid min-w-0 gap-3 sm:gap-4 lg:grid-cols-[15rem_1fr]">
        <nav aria-label="設定分類" className="min-w-0">
          <ul
            className="no-scrollbar m-0 flex snap-x snap-mandatory scroll-px-1.5 list-none gap-1 overflow-x-auto rounded-xl border p-1.5 lg:flex-col lg:p-2"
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
                    className={`flex w-full shrink-0 snap-start items-center gap-2.5 whitespace-nowrap rounded-lg px-3 py-2.5 text-left text-xs font-medium transition-colors sm:text-sm lg:py-2 ${
                      active
                        ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                        : 'text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]'
                    }`}
                  >
                    <Icon aria-hidden="true" className="h-4 w-4 shrink-0" />
                    <span className="whitespace-nowrap">{cat.label}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </nav>

        <section
          className="min-w-0 rounded-xl border p-3.5 sm:p-5"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="mb-5 border-b pb-3" style={{ borderColor: 'var(--border-subtle)' }}>
            <h2 className="text-base font-bold tracking-tight">{activeMeta.label}</h2>
            <p className="mt-0.5 text-xs" style={{ color: 'var(--text-muted)' }}>{activeMeta.desc}</p>
          </div>

          {activeCat === 'output' && (
            <OutputSettingsPanel
              output={settings.output}
              onChange={(output) => setSettings({ ...settings, output })}
              saving={savingKey === 'output'}
              validatingDir={validatingDir === 'outDir'}
              onValidateDir={(path) => void handleValidateDir('outDir', path)}
              onSave={(output) => saveSection('output', output, '檔案輸出設定已儲存')}
              mpvInfo={mpvInfo}
            />
          )}
          {activeCat === 'recorder' && (
            <RecorderSettingsPanel
              recorder={settings.recorder}
              onChange={(recorder) => setSettings({ ...settings, recorder })}
              saving={savingKey === 'recorder'}
              onSave={(recorder) => saveSection('recorder', recorder, '錄製設定已儲存')}
            />
          )}
          {activeCat === 'danmaku' && (
            <DanmakuSettingsPanel
              danmaku={settings.danmaku}
              onChange={(danmaku) => setSettings({ ...settings, danmaku })}
              saving={savingKey === 'danmaku'}
              onSave={(danmaku) => saveSection('danmaku', danmaku, '彈幕設定已儲存')}
            />
          )}
          {activeCat === 'postprocessing' && (
            <PostprocessingSettingsPanel
              postprocessing={settings.postprocessing}
              onChange={(postprocessing) => setSettings({ ...settings, postprocessing })}
              saving={savingKey === 'postprocessing'}
              onSave={(postprocessing) => saveSection('postprocessing', postprocessing, '檔案處理設定已儲存')}
            />
          )}
          {activeCat === 'space' && (
            <SpaceSettingsPanel
              space={settings.space}
              onChange={(space) => setSettings({ ...settings, space })}
              saving={savingKey === 'space'}
              onSave={(space) => saveSection('space', space, '硬碟空間設定已儲存')}
            />
          )}
          {activeCat === 'biliApi' && (
            <BiliApiSettingsPanel
              biliApi={settings.biliApi}
              saving={savingKey === 'biliApi'}
              onSave={(payload) => saveSection('biliApi', payload, 'BILI API 位址設定已儲存')}
              onWarn={(msg) => notify(msg, 'warning')}
            />
          )}
          {activeCat === 'header' && (
            <HeaderSettingsPanel
              header={settings.header}
              onChange={(header) => setSettings({ ...settings, header })}
              saving={savingKey === 'header'}
              validatingCookie={validatingCookie}
              cookieStatus={cookieStatus}
              cookieStatusLoading={cookieStatusLoading}
              onRefreshCookieStatus={() => void loadCookieStatus()}
              onValidateCookie={(cookie) => void handleValidateCookie(cookie)}
              onSave={(header) => saveSection('header', header, '網路請求與 Cookie 設定已儲存')}
            />
          )}
          {activeCat === 'logging' && (
            <LoggingSettingsPanel
              logging={settings.logging}
              onChange={(logging) => setSettings({ ...settings, logging })}
              saving={savingKey === 'logging'}
              validatingDir={validatingDir === 'logDir'}
              onValidateDir={(path) => void handleValidateDir('logDir', path)}
              onSave={(logging) => saveSection('logging', logging, '日誌設定已儲存')}
            />
          )}
          {activeCat === 'notifications' && (
            <NotificationSettingsPanel
              settings={settings}
              savingKey={savingKey}
              onSaveSection={(key, payload) => saveSection(key, payload, '通知管道設定已儲存')}
            />
          )}
          {activeCat === 'webhooks' && (
            <WebhookSettingsPanel
              webhooks={settings.webhooks ?? []}
              saving={savingKey === 'webhooks'}
              onSaveWebhooks={(nextList: WebhookSettings[]) => saveSection('webhooks', nextList, 'Webhook 清單已更新')}
            />
          )}
        </section>
      </div>
    </div>
  );
}
