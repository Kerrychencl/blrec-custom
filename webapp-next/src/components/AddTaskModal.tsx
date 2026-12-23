import { useId, useMemo, useState, type FormEvent } from 'react';
import { CheckCircle2, AlertCircle } from 'lucide-react';
import { api } from '../api/client';
import { useToast } from '../context/ToastContext';
import { Modal } from './Modal';

interface AddTaskModalProps {
  open: boolean;
  onClose: () => void;
  onAdded: () => void;
}

interface BatchResult {
  roomId: number;
  status: 'added' | 'exists' | 'failed';
  message: string;
}

function parseRoomIds(raw: string): { valid: number[]; invalidTokens: string[] } {
  const tokens = raw
    .split(/[\s,，;；]+/)
    .map((s) => s.trim())
    .filter(Boolean);

  const seen = new Set<number>();
  const valid: number[] = [];
  const invalidTokens: string[] = [];

  for (const token of tokens) {
    let parsed: number | null = null;
    if (/^\d+$/.test(token)) {
      const n = Number(token);
      if (Number.isSafeInteger(n) && n > 0) parsed = n;
    } else {
      const urlMatch = token.match(/live\.bilibili\.com\/(?:h5\/)?(\d+)/i);
      if (urlMatch) {
        const n = Number(urlMatch[1]);
        if (Number.isSafeInteger(n) && n > 0) parsed = n;
      }
    }

    if (parsed !== null) {
      if (!seen.has(parsed)) {
        seen.add(parsed);
        valid.push(parsed);
      }
    } else {
      invalidTokens.push(token);
    }
  }

  return { valid, invalidTokens };
}

export function AddTaskModal({ open, onClose, onAdded }: AddTaskModalProps) {
  const [input, setInput] = useState('');
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [results, setResults] = useState<BatchResult[]>([]);
  const inputId = useId();
  const hintId = useId();
  const { notify } = useToast();

  const parsed = useMemo(() => parseRoomIds(input), [input]);

  const handleClose = () => {
    if (submitting) return;
    setInput('');
    setError('');
    setProgress(null);
    setResults([]);
    onClose();
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (parsed.valid.length === 0) {
      setError('請輸入至少一個有效的房間號，或貼上 Bilibili 直播間網址。');
      return;
    }

    setError('');
    setResults([]);
    setSubmitting(true);
    setProgress({ done: 0, total: parsed.valid.length });

    const batchResults: BatchResult[] = [];
    let addedCount = 0;

    for (let i = 0; i < parsed.valid.length; i += 1) {
      const roomId = parsed.valid[i];
      try {
        const res = await api.addTask(roomId);
        const realId = res.data?.room_id ?? roomId;
        addedCount += 1;
        batchResults.push({
          roomId: realId,
          status: 'added',
          message: realId !== roomId ? `已新增（真實房號 ${realId}）` : '新增成功',
        });
      } catch (err) {
        const msg = err instanceof Error ? err.message : '新增失敗';
        const isExists = /exist|already|409/i.test(msg);
        batchResults.push({
          roomId,
          status: isExists ? 'exists' : 'failed',
          message: isExists ? '房間已存在' : msg,
        });
      }
      setProgress({ done: i + 1, total: parsed.valid.length });
      setResults([...batchResults]);
    }

    setSubmitting(false);
    if (addedCount > 0) {
      onAdded();
    }

    if (parsed.valid.length === 1 && addedCount === 1) {
      notify(`已新增房間 ${batchResults[0].roomId}`, 'success');
      setInput('');
      setProgress(null);
      setResults([]);
      onClose();
    } else {
      const failCount = batchResults.filter((r) => r.status === 'failed').length;
      const existCount = batchResults.filter((r) => r.status === 'exists').length;
      notify(
        `批量新增完成：成功 ${addedCount} 間${existCount ? `，已存在 ${existCount} 間` : ''}${failCount ? `，失敗 ${failCount} 間` : ''}`,
        failCount > 0 ? 'warning' : 'success'
      );
    }
  };

  return (
    <Modal
      open={open}
      onClose={handleClose}
      title="新增監控房間"
      subtitle="支援單筆或批量貼上多個房間號與直播間網址"
      size="sm"
      footer={
        <>
          <button
            type="button"
            disabled={submitting}
            onClick={handleClose}
            className="min-h-[44px] flex-1 rounded-md border px-3 py-2 text-sm font-medium transition-colors hover:bg-[var(--bg-hover)] sm:min-h-0 sm:flex-none sm:py-1.5"
            style={{ borderColor: 'var(--border-strong)' }}
          >
            {results.length > 0 && !submitting ? '完成關閉' : '取消'}
          </button>
          <button
            type="submit"
            form="add-room-form"
            disabled={submitting}
            className="min-h-[44px] flex-1 rounded-md px-4 py-2 text-sm font-semibold transition-opacity disabled:opacity-60 sm:min-h-0 sm:flex-none sm:py-1.5"
            style={{
              background: 'var(--primary-btn)',
              color: 'var(--primary-btn-text)',
            }}
          >
            {submitting && progress
              ? `新增中 (${progress.done}/${progress.total})...`
              : parsed.valid.length > 1
                ? `批量新增 ${parsed.valid.length} 個房間`
                : '確認新增'}
          </button>
        </>
      }
    >
      <form id="add-room-form" onSubmit={handleSubmit} className="space-y-3">
        <div>
          <label htmlFor={inputId} className="mb-1.5 block text-sm font-medium">
            房間號或直播間網址 <span aria-hidden="true" style={{ color: 'var(--live)' }}>*</span>
          </label>
          <textarea
            id={inputId}
            name="roomIds"
            rows={5}
            value={input}
            onChange={(e) => {
              setInput(e.target.value);
              if (error) setError('');
            }}
            placeholder={'每行一個，或用空白／逗號分隔，例如：\n22637261\nhttps://live.bilibili.com/21452505\n6154037, 25034104'}
            aria-describedby={hintId}
            aria-invalid={Boolean(error) || undefined}
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            required
            className="font-mono-num w-full rounded-md border px-3 py-2 text-xs"
            style={{
              background: 'var(--bg-subtle)',
              borderColor: error ? 'var(--danger)' : 'var(--border-strong)',
              color: 'var(--text-primary)',
            }}
          />
          <div id={hintId} className="mt-1.5 flex flex-col gap-1 text-xs sm:flex-row sm:items-center sm:justify-between" style={{ color: 'var(--text-muted)' }}>
            <span>支援短號、真實房間號與網址，自動過濾重複項目。</span>
            {parsed.valid.length > 0 && (
              <span className="font-mono-num font-medium" style={{ color: 'var(--text-secondary)' }}>
                已辨識 {parsed.valid.length} 個
              </span>
            )}
          </div>
          {parsed.invalidTokens.length > 0 && (
            <p className="mt-1 text-xs" style={{ color: 'var(--warn)' }}>
              已忽略無法辨識項目：{parsed.invalidTokens.slice(0, 3).join('、')}
              {parsed.invalidTokens.length > 3 ? ` 等 ${parsed.invalidTokens.length} 項` : ''}
            </p>
          )}
          {error && (
            <p role="alert" className="mt-1.5 text-xs font-medium" style={{ color: 'var(--danger)' }}>
              {error}
            </p>
          )}
        </div>

        {results.length > 0 && (
          <div
            className="scroller max-h-40 space-y-1 overflow-y-auto rounded-md border p-2.5 text-xs"
            style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
          >
            {results.map((r) => (
              <div key={r.roomId} className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5">
                <span className="font-mono-num font-medium">#{r.roomId}</span>
                <span
                  className="inline-flex min-w-0 items-center gap-1 break-all"
                  style={{
                    color:
                      r.status === 'added'
                        ? 'var(--ok)'
                        : r.status === 'exists'
                          ? 'var(--text-muted)'
                          : 'var(--danger)',
                  }}
                >
                  {r.status === 'added' ? (
                    <CheckCircle2 aria-hidden="true" className="h-3.5 w-3.5 shrink-0" />
                  ) : (
                    <AlertCircle aria-hidden="true" className="h-3.5 w-3.5 shrink-0" />
                  )}
                  {r.message}
                </span>
              </div>
            ))}
          </div>
        )}
      </form>
    </Modal>
  );
}
