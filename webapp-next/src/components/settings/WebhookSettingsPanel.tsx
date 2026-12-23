import { useState, type FormEvent } from 'react';
import { Pencil, Plus, Save, Trash2 } from 'lucide-react';
import { WEBHOOK_EVENT_LABELS } from '../../lib/constants';
import type { WebhookEventSettings, WebhookSettings } from '../../types/api';
import { Modal } from '../Modal';

function createDefaultWebhook(): WebhookSettings {
  return {
    url: '',
    liveBegan: true,
    liveEnded: true,
    roomChange: true,
    recordingStarted: true,
    recordingFinished: true,
    recordingCancelled: true,
    videoFileCreated: true,
    videoFileCompleted: true,
    danmakuFileCreated: true,
    danmakuFileCompleted: true,
    rawDanmakuFileCreated: true,
    rawDanmakuFileCompleted: true,
    coverImageDownloaded: true,
    videoPostprocessingCompleted: true,
    postprocessingCompleted: true,
    spaceNoEnough: true,
    errorOccurred: true,
  };
}

interface WebhookSettingsPanelProps {
  webhooks: WebhookSettings[];
  saving: boolean;
  onSaveWebhooks: (nextList: WebhookSettings[]) => Promise<void>;
}

export function WebhookSettingsPanel({
  webhooks,
  saving,
  onSaveWebhooks,
}: WebhookSettingsPanelProps) {
  const [editIndex, setEditIndex] = useState<number | null>(null);
  const [isNew, setIsNew] = useState(false);
  const [draft, setDraft] = useState<WebhookSettings>(() => createDefaultWebhook());
  const [urlError, setUrlError] = useState('');

  const openAdd = () => {
    setDraft(createDefaultWebhook());
    setUrlError('');
    setIsNew(true);
    setEditIndex(-1);
  };

  const openEdit = (idx: number) => {
    setDraft({ ...webhooks[idx] });
    setUrlError('');
    setIsNew(false);
    setEditIndex(idx);
  };

  const closeModal = () => {
    setEditIndex(null);
    setUrlError('');
  };

  const handleSaveModal = async (e: FormEvent) => {
    e.preventDefault();
    const cleaned = draft.url.trim();
    if (!/^https?:\/\/.+/.test(cleaned)) {
      setUrlError('請輸入以 http:// 或 https:// 開頭的有效網址。');
      return;
    }
    const item: WebhookSettings = { ...draft, url: cleaned };
    const next = isNew
      ? [...webhooks, item]
      : webhooks.map((w, i) => (i === editIndex ? item : w));
    await onSaveWebhooks(next);
    closeModal();
  };

  const handleDelete = async (idx: number) => {
    const next = webhooks.filter((_, i) => i !== idx);
    await onSaveWebhooks(next);
  };

  const setAllEvents = (val: boolean) => {
    setDraft((prev) => {
      const next = { ...prev };
      for (const item of WEBHOOK_EVENT_LABELS) {
        next[item.key] = val;
      }
      return next;
    });
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
          事件發生時以 HTTP POST JSON 推送至指定端點（最多 50 組）。
        </p>
        <button
          type="button"
          disabled={saving || webhooks.length >= 50}
          onClick={openAdd}
          className="inline-flex min-h-10 w-full shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50 sm:min-h-0 sm:w-auto"
          style={{ background: 'var(--accent-strong)' }}
        >
          <Plus aria-hidden="true" className="h-3.5 w-3.5" />
          新增 Webhook
        </button>
      </div>

      {webhooks.length === 0 ? (
        <div
          className="rounded-xl border py-10 text-center text-xs"
          style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
        >
          尚未設定任何 Webhook。
        </div>
      ) : (
        <ul className="m-0 list-none space-y-2.5 p-0">
          {webhooks.map((wh, idx) => {
            const enabledCount = WEBHOOK_EVENT_LABELS.filter((e) => wh[e.key]).length;
            return (
              <li
                key={`${wh.url}-${idx}`}
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border p-3.5"
                style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
              >
                <div className="min-w-0 flex-1">
                  <div className="font-mono-num truncate text-sm font-medium">{wh.url}</div>
                  <div className="mt-1 text-xs" style={{ color: 'var(--text-muted)' }}>
                    已訂閱 {enabledCount} / {WEBHOOK_EVENT_LABELS.length} 項事件
                  </div>
                </div>
                <div className="flex w-full items-center justify-end gap-1.5 sm:w-auto">
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => openEdit(idx)}
                    className="flex h-9 items-center gap-1 rounded-md border px-2.5 text-xs font-medium hover:bg-[var(--bg-hover)] sm:h-8"
                    style={{ borderColor: 'var(--border-strong)' }}
                  >
                    <Pencil aria-hidden="true" className="h-3.5 w-3.5" />
                    編輯
                  </button>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => void handleDelete(idx)}
                    className="flex h-9 items-center gap-1 rounded-md border px-2.5 text-xs font-medium hover:bg-[var(--danger-soft)] sm:h-8"
                    style={{ borderColor: 'var(--border-strong)', color: 'var(--danger)' }}
                  >
                    <Trash2 aria-hidden="true" className="h-3.5 w-3.5" />
                    刪除
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <Modal
        open={editIndex !== null}
        onClose={closeModal}
        title={isNew ? '新增 Webhook' : '編輯 Webhook'}
        size="md"
        footer={
          <>
            <button
              type="button"
              disabled={saving}
              onClick={closeModal}
              className="min-h-10 flex-1 rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-[var(--bg-hover)] sm:min-h-0 sm:flex-none"
              style={{ borderColor: 'var(--border-strong)' }}
            >
              取消
            </button>
            <button
              type="submit"
              form="webhook-edit-form"
              disabled={saving}
              className="inline-flex min-h-10 flex-1 items-center justify-center gap-1.5 rounded-md px-4 py-1.5 text-sm font-semibold text-white disabled:opacity-60 sm:min-h-0 sm:flex-none"
              style={{ background: 'var(--accent-strong)' }}
            >
              <Save aria-hidden="true" className="h-4 w-4" />
              {saving ? '儲存中...' : '儲存 Webhook'}
            </button>
          </>
        }
      >
        <form id="webhook-edit-form" onSubmit={handleSaveModal} className="space-y-4">
          <div>
            <label htmlFor="webhook-url" className="mb-1 block text-xs font-medium">
              端點網址 (URL) <span aria-hidden="true" style={{ color: 'var(--live)' }}>*</span>
            </label>
            <input
              id="webhook-url"
              type="url"
              value={draft.url}
              onChange={(e) => {
                setDraft((prev) => ({ ...prev, url: e.target.value }));
                if (urlError) setUrlError('');
              }}
              placeholder="https://example.com/webhook"
              required
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              className="font-mono-num w-full rounded-md border px-3 py-2 text-xs"
              style={{
                background: 'var(--bg-subtle)',
                borderColor: urlError ? 'var(--danger)' : 'var(--border-strong)',
                color: 'var(--text-primary)',
              }}
            />
            {urlError && (
              <p role="alert" className="mt-1 text-xs" style={{ color: 'var(--danger)' }}>
                {urlError}
              </p>
            )}
          </div>

          <fieldset className="space-y-2 rounded-lg border p-3.5" style={{ borderColor: 'var(--border-subtle)' }}>
            <legend className="px-1.5 text-xs font-semibold">訂閱事件</legend>
            <div className="flex items-center justify-end gap-2 text-xs">
              <button
                type="button"
                onClick={() => setAllEvents(true)}
                className="px-2 py-1.5 underline sm:px-1 sm:py-0"
                style={{ color: 'var(--accent)' }}
              >
                全選
              </button>
              <button
                type="button"
                onClick={() => setAllEvents(false)}
                className="px-2 py-1.5 underline sm:px-1 sm:py-0"
                style={{ color: 'var(--text-muted)' }}
              >
                全不選
              </button>
            </div>
            <div className="flex flex-col gap-1.5">
              {WEBHOOK_EVENT_LABELS.map(({ key, label }) => {
                const checked = Boolean(draft[key as keyof WebhookEventSettings]);
                return (
                  <div
                    key={key}
                    className="flex items-center justify-between gap-2 rounded px-2.5 py-1.5 text-xs hover:bg-[var(--bg-hover)]"
                  >
                    <span>{label}</span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={checked}
                      aria-label={label}
                      onClick={() =>
                        setDraft((prev) => ({ ...prev, [key]: !checked }))
                      }
                      className="app-switch shrink-0"
                    >
                      <span className="app-switch-thumb" />
                    </button>
                  </div>
                );
              })}
            </div>
          </fieldset>
        </form>
      </Modal>
    </div>
  );
}
