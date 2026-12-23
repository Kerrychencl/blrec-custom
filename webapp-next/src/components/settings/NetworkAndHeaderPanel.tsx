import { useEffect, useState, type FormEvent } from 'react';
import { AlertTriangle, CheckCircle2, RefreshCw, Save, ShieldCheck } from 'lucide-react';
import type { CookieStatus, Settings } from '../../types/api';

const inputStyle = {
  background: 'var(--bg-subtle)',
  borderColor: 'var(--border-strong)',
  color: 'var(--text-primary)',
};

function parseUrlLines(text: string): string[] {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
}

interface BiliApiSettingsPanelProps {
  biliApi: Settings['biliApi'];
  saving: boolean;
  onSave: (payload: Settings['biliApi']) => Promise<void>;
  onWarn: (message: string) => void;
}

export function BiliApiSettingsPanel({
  biliApi,
  saving,
  onSave,
  onWarn,
}: BiliApiSettingsPanelProps) {
  const [apiUrlsText, setApiUrlsText] = useState(() => ({
    baseApiUrls: (biliApi?.baseApiUrls ?? []).join('\n'),
    baseLiveApiUrls: (biliApi?.baseLiveApiUrls ?? []).join('\n'),
    basePlayInfoApiUrls: (biliApi?.basePlayInfoApiUrls ?? []).join('\n'),
  }));

  useEffect(() => {
    setApiUrlsText({
      baseApiUrls: (biliApi?.baseApiUrls ?? []).join('\n'),
      baseLiveApiUrls: (biliApi?.baseLiveApiUrls ?? []).join('\n'),
      basePlayInfoApiUrls: (biliApi?.basePlayInfoApiUrls ?? []).join('\n'),
    });
  }, [biliApi]);

  return (
    <form
      onSubmit={(e: FormEvent) => {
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
          onWarn('每個 API 類別至少需填寫一個有效網址');
          return;
        }
        void onSave(payload);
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
          disabled={saving}
          className="inline-flex min-h-[42px] w-full items-center justify-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60 sm:min-h-0 sm:w-auto"
          style={{ background: 'var(--accent-strong)' }}
        >
          <Save aria-hidden="true" className="h-4 w-4" />
          {saving ? '儲存中...' : '儲存 BILI API 設定'}
        </button>
      </div>
    </form>
  );
}

interface HeaderSettingsPanelProps {
  header: Settings['header'];
  onChange: (next: Settings['header']) => void;
  saving: boolean;
  validatingCookie: boolean;
  cookieStatus: CookieStatus | null;
  cookieStatusLoading: boolean;
  onRefreshCookieStatus: () => void;
  onValidateCookie: (cookie: string) => void;
  onSave: (header: Settings['header']) => Promise<void>;
}

export function HeaderSettingsPanel({
  header,
  onChange,
  saving,
  validatingCookie,
  cookieStatus,
  cookieStatusLoading,
  onRefreshCookieStatus,
  onValidateCookie,
  onSave,
}: HeaderSettingsPanelProps) {
  return (
    <form
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        void onSave({
          userAgent: header.userAgent.trim(),
          cookie: header.cookie.trim(),
        });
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
                onClick={onRefreshCookieStatus}
                className="inline-flex h-9 cursor-pointer items-center gap-1 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50 sm:h-7 sm:px-2.5"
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
                className="font-mono-num mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs sm:gap-x-5"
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
          value={header.userAgent}
          onChange={(e) => onChange({ ...header, userAgent: e.target.value })}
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
          value={header.cookie}
          onChange={(e) => onChange({ ...header, cookie: e.target.value })}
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
            onClick={() => onValidateCookie(header.cookie)}
            className="inline-flex min-h-10 items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:min-h-0"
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
          disabled={saving}
          className="inline-flex min-h-[42px] w-full items-center justify-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60 sm:min-h-0 sm:w-auto"
          style={{ background: 'var(--accent-strong)' }}
        >
          <CheckCircle2 aria-hidden="true" className="h-4 w-4" />
          {saving ? '儲存中...' : '儲存網路請求設定'}
        </button>
      </div>
    </form>
  );
}
