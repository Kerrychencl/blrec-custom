import { useEffect, useRef, useState, type FormEvent } from 'react';
import { CheckCircle2, Trash2 } from 'lucide-react';
import { api } from '../api/client';
import { useToast } from '../context/ToastContext';
import { PATH_TEMPLATE_PATTERN } from '../lib/constants';
import type { Settings, TaskOptions } from '../types/api';
import { Modal } from './Modal';
import {
  TaskDanmakuTab,
  TaskHeaderTab,
  TaskPostprocessTab,
} from './task-settings/TaskExtraTabs';
import {
  TaskOutputTab,
  TaskRecorderTab,
  type SectionKey,
} from './task-settings/TaskOutputAndRecorderTabs';

interface TaskSettingsModalProps {
  roomId: number | null;
  roomLabel: string;
  onClose: () => void;
  onSaved: () => void;
  onRemove?: () => void;
}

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
          <TaskOutputTab
            draft={draft}
            globalSettings={globalSettings}
            setField={setField}
            enableCustom={enableCustom}
            isInherited={isInherited}
            pathError={pathError}
            onClearPathError={() => setPathError('')}
          />
          <TaskRecorderTab
            draft={draft}
            globalSettings={globalSettings}
            setField={setField}
            enableCustom={enableCustom}
            isInherited={isInherited}
          />
          <TaskDanmakuTab
            draft={draft}
            globalSettings={globalSettings}
            setField={setField}
            enableCustom={enableCustom}
            isInherited={isInherited}
          />
          <TaskPostprocessTab
            draft={draft}
            globalSettings={globalSettings}
            setField={setField}
            enableCustom={enableCustom}
            isInherited={isInherited}
          />
          <TaskHeaderTab
            draft={draft}
            globalSettings={globalSettings}
            setField={setField}
            enableCustom={enableCustom}
            isInherited={isInherited}
            testingCookie={testingCookie}
            onTestCookie={() => void handleTestCookie()}
          />
        </form>
      )}
    </Modal>
  );
}
