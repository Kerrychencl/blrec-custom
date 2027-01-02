import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { CheckCircle2, AlertTriangle, XCircle, Info, X } from 'lucide-react';

export type ToastKind = 'success' | 'error' | 'warning' | 'info';

interface ToastItem {
  id: number;
  kind: ToastKind;
  message: string;
}

interface ToastContextValue {
  notify: (message: string, kind?: ToastKind) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);
let nextId = 1;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const timersRef = useRef<Map<number, number>>(new Map());

  const dismiss = useCallback((id: number) => {
    const timerId = timersRef.current.get(id);
    if (timerId !== undefined) {
      window.clearTimeout(timerId);
      timersRef.current.delete(id);
    }
    setItems((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const notify = useCallback((message: string, kind: ToastKind = 'info') => {
    const id = nextId++;
    setItems((prev) => {
      const next = [...prev, { id, kind, message }];
      if (next.length > 5) {
        const evicted = next.slice(0, next.length - 5);
        for (const old of evicted) {
          const oldTimer = timersRef.current.get(old.id);
          if (oldTimer !== undefined) {
            window.clearTimeout(oldTimer);
            timersRef.current.delete(old.id);
          }
        }
        return next.slice(-5);
      }
      return next;
    });
    const timerId = window.setTimeout(() => {
      timersRef.current.delete(id);
      setItems((prev) => prev.filter((item) => item.id !== id));
    }, kind === 'error' ? 5500 : 3500);
    timersRef.current.set(id, timerId);
  }, []);

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      timers.forEach((timerId) => window.clearTimeout(timerId));
      timers.clear();
    };
  }, []);

  return (
    <ToastContext.Provider value={{ notify }}>
      {children}
      <div
        aria-live="polite"
        aria-atomic="false"
        className="pointer-events-none fixed inset-x-3 bottom-[calc(var(--mobile-nav-height)+var(--safe-bottom)+0.75rem)] z-50 flex flex-col gap-2 md:inset-x-auto md:right-4 md:bottom-4 md:w-[min(92vw,24rem)]"
      >
        {items.map((item) => {
          const Icon =
            item.kind === 'success'
              ? CheckCircle2
              : item.kind === 'error'
                ? XCircle
                : item.kind === 'warning'
                  ? AlertTriangle
                  : Info;
          const borderColor =
            item.kind === 'success'
              ? 'var(--ok)'
              : item.kind === 'error'
                ? 'var(--danger)'
                : item.kind === 'warning'
                  ? 'var(--warn)'
                  : 'var(--accent)';
          return (
            <div
              key={item.id}
              role={item.kind === 'error' ? 'alert' : 'status'}
              style={{
                background: 'var(--bg-elevated)',
                borderColor,
                boxShadow: 'var(--shadow-modal)',
              }}
              className="pointer-events-auto flex items-start gap-2.5 rounded-lg border px-3.5 py-2.5 text-sm"
            >
              <Icon
                aria-hidden="true"
                className="mt-0.5 h-4 w-4 shrink-0"
                style={{ color: borderColor }}
              />
              <span className="min-w-0 flex-1 break-words">{item.message}</span>
              <button
                type="button"
                onClick={() => dismiss(item.id)}
                aria-label="關閉提示"
                className="rounded p-1.5 opacity-70 hover:opacity-100 sm:p-0.5"
              >
                <X aria-hidden="true" className="h-4 w-4" />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error('useToast must be used inside ToastProvider');
  return ctx;
}
