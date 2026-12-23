import { useState, type FormEvent } from 'react';
import { Save } from 'lucide-react';
import type { NotificationCommonFields, Settings } from '../../types/api';

type NotifierKey =
  | 'emailNotification'
  | 'serverchanNotification'
  | 'pushdeerNotification'
  | 'pushplusNotification'
  | 'telegramNotification'
  | 'barkNotification';

interface NotifierSpec {
  key: NotifierKey;
  label: string;
  messageTypes: ReadonlyArray<string>;
  fields: ReadonlyArray<{
    name: string;
    label: string;
    type?: 'text' | 'password' | 'number' | 'email' | 'url';
    placeholder?: string;
  }>;
}

const NOTIFIER_SPECS: ReadonlyArray<NotifierSpec> = [
  {
    key: 'emailNotification',
    label: '電子郵件 (SMTP)',
    messageTypes: ['html', 'text'],
    fields: [
      { name: 'srcAddr', label: '寄件人信箱', type: 'email', placeholder: 'sender@example.com' },
      { name: 'dstAddr', label: '收件人信箱', type: 'email', placeholder: 'receiver@example.com' },
      { name: 'authCode', label: 'SMTP 授權碼 / 密碼', type: 'password' },
      { name: 'smtpHost', label: 'SMTP 伺服器位址', placeholder: 'smtp.163.com' },
      { name: 'smtpPort', label: 'SMTP 連接埠', type: 'number', placeholder: '465' },
    ],
  },
  {
    key: 'telegramNotification',
    label: 'Telegram',
    messageTypes: ['html', 'markdown'],
    fields: [
      { name: 'token', label: 'Bot Token', type: 'password', placeholder: '123456789:AA...' },
      { name: 'chatid', label: 'Chat ID', placeholder: '例如 123456789 或 -100...' },
      { name: 'server', label: '自訂 API 伺服器（選填）', type: 'url', placeholder: 'https://api.telegram.org' },
    ],
  },
  {
    key: 'barkNotification',
    label: 'Bark',
    messageTypes: ['markdown', 'text'],
    fields: [
      { name: 'server', label: '伺服器網址', type: 'url', placeholder: 'https://api.day.app' },
      { name: 'pushkey', label: 'Push Key', type: 'password' },
    ],
  },
  {
    key: 'serverchanNotification',
    label: 'Server 醬',
    messageTypes: ['markdown'],
    fields: [{ name: 'sendkey', label: 'SendKey', type: 'password' }],
  },
  {
    key: 'pushdeerNotification',
    label: 'PushDeer',
    messageTypes: ['markdown', 'text'],
    fields: [
      { name: 'server', label: '伺服器網址（選填）', type: 'url', placeholder: 'https://api2.pushdeer.com' },
      { name: 'pushkey', label: 'PushKey', type: 'password' },
    ],
  },
  {
    key: 'pushplusNotification',
    label: 'PushPlus',
    messageTypes: ['markdown', 'text', 'html'],
    fields: [
      { name: 'token', label: 'Token', type: 'password' },
      { name: 'topic', label: '群組代碼 (Topic，選填)' },
    ],
  },
];

const TEMPLATE_GROUPS = [
  { prefix: 'began', label: '開播通知範本' },
  { prefix: 'ended', label: '下播通知範本' },
  { prefix: 'space', label: '硬碟空間不足通知範本' },
  { prefix: 'error', label: '錯誤異常通知範本' },
] as const;

interface NotificationSettingsPanelProps {
  settings: Settings;
  savingKey: string | null;
  onSaveSection: (sectionKey: NotifierKey, payload: Record<string, unknown>) => Promise<void>;
}

export function NotificationSettingsPanel({
  settings,
  savingKey,
  onSaveSection,
}: NotificationSettingsPanelProps) {
  const [activeKey, setActiveKey] = useState<NotifierKey>('telegramNotification');
  const [drafts, setDrafts] = useState<Record<NotifierKey, Record<string, unknown>>>(() => ({
    emailNotification: { ...settings.emailNotification },
    serverchanNotification: { ...settings.serverchanNotification },
    pushdeerNotification: { ...settings.pushdeerNotification },
    pushplusNotification: { ...settings.pushplusNotification },
    telegramNotification: { ...settings.telegramNotification },
    barkNotification: { ...settings.barkNotification },
  }));

  const spec = NOTIFIER_SPECS.find((s) => s.key === activeKey)!;
  const current = drafts[activeKey] as unknown as NotificationCommonFields & Record<string, unknown>;
  const isSaving = savingKey === activeKey;

  const updateField = (name: string, value: unknown) => {
    setDrafts((prev) => ({
      ...prev,
      [activeKey]: {
        ...prev[activeKey],
        [name]: value,
      },
    }));
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    await onSaveSection(activeKey, drafts[activeKey]);
  };

  const inputStyle = {
    background: 'var(--bg-subtle)',
    borderColor: 'var(--border-strong)',
    color: 'var(--text-primary)',
  };

  return (
    <div className="space-y-4">
      <div className="no-scrollbar flex gap-1.5 overflow-x-auto pb-1 sm:flex-wrap sm:overflow-visible sm:pb-0">
        {NOTIFIER_SPECS.map((item) => {
          const enabled = Boolean((drafts[item.key] as Record<string, unknown>).enabled);
          const active = item.key === activeKey;
          return (
            <button
              key={item.key}
              type="button"
              aria-pressed={active}
              onClick={() => setActiveKey(item.key)}
              className="flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border px-3 py-2 text-xs font-medium transition-colors sm:py-1.5"
              style={{
                borderColor: active ? 'var(--accent)' : 'var(--border-subtle)',
                background: active ? 'var(--accent-soft)' : 'var(--bg-subtle)',
                color: active ? 'var(--accent)' : 'var(--text-secondary)',
              }}
            >
              <span
                className="h-2 w-2 rounded-full"
                style={{ background: enabled ? 'var(--ok)' : 'var(--text-muted)' }}
              />
              {item.label}
            </button>
          );
        })}
      </div>

      <form onSubmit={handleSubmit} className="space-y-4">
        <div
          className="flex items-center justify-between gap-4 rounded-lg border px-4 py-3"
          style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
        >
          <div>
            <div className="text-sm font-semibold">啟用 {spec.label} 通知</div>
            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
              開啟後將依照下方啟用的事件自動發送推播
            </div>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={Boolean(current.enabled)}
            aria-label={`啟用 ${spec.label} 通知`}
            onClick={() => updateField('enabled', !current.enabled)}
            className="app-switch shrink-0"
          >
            <span className="app-switch-thumb" />
          </button>
        </div>

        <fieldset className="space-y-3 rounded-lg border p-4" style={{ borderColor: 'var(--border-subtle)' }}>
          <legend className="px-1.5 text-sm font-semibold">連線與認證參數</legend>
          <div className="grid gap-3 sm:grid-cols-2">
            {spec.fields.map((f) => {
              const id = `notif-${activeKey}-${f.name}`;
              return (
                <div key={f.name}>
                  <label htmlFor={id} className="mb-1 block text-xs font-medium">
                    {f.label}
                  </label>
                  <input
                    id={id}
                    type={f.type ?? 'text'}
                    value={String(current[f.name] ?? '')}
                    onChange={(e) =>
                      updateField(
                        f.name,
                        f.type === 'number' ? Number(e.target.value) || 0 : e.target.value
                      )
                    }
                    placeholder={f.placeholder}
                    autoCapitalize="none"
                    autoCorrect="off"
                    spellCheck={false}
                    className="font-mono-num w-full rounded-md border px-3 py-1.5 text-xs"
                    style={inputStyle}
                  />
                </div>
              );
            })}
          </div>
        </fieldset>

        <fieldset className="space-y-2 rounded-lg border p-4" style={{ borderColor: 'var(--border-subtle)' }}>
          <legend className="px-1.5 text-sm font-semibold">觸發事件</legend>
          <div className="flex flex-col gap-2">
            {(
              [
                ['notifyBegan', '開播通知'],
                ['notifyEnded', '下播通知'],
                ['notifySpace', '硬碟空間不足'],
                ['notifyError', '異常錯誤通知'],
              ] as const
            ).map(([field, label]) => (
              <div
                key={field}
                className="flex items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs font-medium"
                style={{ borderColor: 'var(--border-subtle)' }}
              >
                <span>{label}</span>
                <button
                  type="button"
                  role="switch"
                  aria-checked={Boolean(current[field])}
                  aria-label={label}
                  onClick={() => updateField(field, !current[field])}
                  className="app-switch shrink-0"
                >
                  <span className="app-switch-thumb" />
                </button>
              </div>
            ))}
          </div>
        </fieldset>

        <details className="rounded-lg border p-3.5" style={{ borderColor: 'var(--border-subtle)' }}>
          <summary className="cursor-pointer text-sm font-semibold">
            進階：自訂通知訊息範本（留空則使用系統預設）
          </summary>
          <div className="mt-3 space-y-4">
            {TEMPLATE_GROUPS.map(({ prefix, label }) => {
              const typeKey = `${prefix}MessageType`;
              const titleKey = `${prefix}MessageTitle`;
              const contentKey = `${prefix}MessageContent`;
              return (
                <div
                  key={prefix}
                  className="space-y-2 rounded-lg border p-3"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-semibold">{label}</span>
                    <div className="flex items-center gap-1.5">
                      <label htmlFor={`tpl-${activeKey}-${typeKey}`} className="text-xs" style={{ color: 'var(--text-muted)' }}>
                        格式
                      </label>
                      <select
                        id={`tpl-${activeKey}-${typeKey}`}
                        value={String(current[typeKey] ?? spec.messageTypes[0])}
                        onChange={(e) => updateField(typeKey, e.target.value)}
                        className="min-h-9 rounded border px-2 py-1 text-xs sm:min-h-0"
                        style={inputStyle}
                      >
                        {spec.messageTypes.map((mt) => (
                          <option key={mt} value={mt}>
                            {mt}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                  <input
                    type="text"
                    value={String(current[titleKey] ?? '')}
                    onChange={(e) => updateField(titleKey, e.target.value)}
                    placeholder="自訂標題範本（選填）"
                    aria-label={`${label} 標題`}
                    className="w-full rounded-md border px-2.5 py-1.5 text-xs"
                    style={inputStyle}
                  />
                  <textarea
                    rows={2}
                    value={String(current[contentKey] ?? '')}
                    onChange={(e) => updateField(contentKey, e.target.value)}
                    placeholder="自訂內容範本（選填）"
                    aria-label={`${label} 內容`}
                    className="font-mono-num w-full rounded-md border px-2.5 py-1.5 text-xs"
                    style={inputStyle}
                  />
                </div>
              );
            })}
          </div>
        </details>

        <div className="flex justify-end">
          <button
            type="submit"
            disabled={isSaving}
            className="inline-flex min-h-[42px] w-full items-center justify-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold text-white transition-opacity disabled:opacity-60 sm:min-h-0 sm:w-auto"
            style={{ background: 'var(--accent-strong)' }}
          >
            <Save aria-hidden="true" className="h-4 w-4" />
            {isSaving ? '儲存中...' : `儲存 ${spec.label} 設定`}
          </button>
        </div>
      </form>
    </div>
  );
}
