import { useEffect, useId, useRef, type ReactNode } from 'react';
import { X } from 'lucide-react';

let openModalCount = 0;
let savedHtmlOverflow = '';

interface ModalProps {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  size?: 'sm' | 'md' | 'lg';
  children: ReactNode;
  footer?: ReactNode;
}

export function Modal({
  open,
  onClose,
  title,
  subtitle,
  size = 'md',
  children,
  footer,
}: ModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (open) {
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    if (openModalCount === 0) {
      savedHtmlOverflow = document.documentElement.style.overflow;
      document.documentElement.style.overflow = 'hidden';
    }
    openModalCount += 1;
    return () => {
      openModalCount = Math.max(0, openModalCount - 1);
      if (openModalCount === 0) {
        document.documentElement.style.overflow = savedHtmlOverflow;
      }
    };
  }, [open]);

  // Mandatory light-dismiss fallback for browsers without native closedby="any"
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if ('closedBy' in HTMLDialogElement.prototype) return;

    const handleBackdropClick = (event: MouseEvent) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const inside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!inside) {
        dialog.close();
      }
    };

    dialog.addEventListener('click', handleBackdropClick);
    return () => dialog.removeEventListener('click', handleBackdropClick);
  }, []);

  const sizeClass =
    size === 'lg' ? 'app-dialog-lg' : size === 'sm' ? 'app-dialog-sm' : '';

  return (
    <dialog
      ref={dialogRef}
      {...({ closedby: 'any' } as Record<string, string>)}
      aria-labelledby={titleId}
      onClose={onClose}
      className={`app-dialog ${sizeClass}`}
    >
      {open && (
        <div className="flex max-h-[min(92dvh,calc(100dvh-var(--safe-top)))] flex-col md:max-h-[min(90dvh,52rem)]">
          <div
            className="flex items-start justify-between gap-4 border-b px-4 py-3 sm:px-5 sm:py-4"
            style={{ borderColor: 'var(--border-subtle)' }}
          >
            <div className="min-w-0">
              <h2 id={titleId} className="min-w-0 break-words text-base font-semibold tracking-tight">
                {title}
              </h2>
              {subtitle && (
                <p className="mt-0.5 text-xs" style={{ color: 'var(--text-muted)' }}>
                  {subtitle}
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="關閉視窗"
              className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md transition-colors hover:bg-[var(--bg-hover)] sm:h-8 sm:w-8"
              style={{ color: 'var(--text-secondary)' }}
            >
              <X aria-hidden="true" className="h-4 w-4" />
            </button>
          </div>
          <div className="scroller min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3 sm:px-5 sm:py-4">
            {children}
          </div>
          {footer && (
            <div
              className="flex flex-wrap items-center justify-end gap-2 border-t px-4 py-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:px-5 sm:pb-3"
              style={{
                borderColor: 'var(--border-subtle)',
                background: 'var(--bg-subtle)',
              }}
            >
              {footer}
            </div>
          )}
        </div>
      )}
    </dialog>
  );
}
