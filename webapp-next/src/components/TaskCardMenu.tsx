import { useEffect, useId, useRef, useState } from 'react';
import {
  ChevronRight,
  MoreHorizontal,
  Play,
  RefreshCw,
  Settings2,
  Square,
  Trash2,
} from 'lucide-react';
import type { TaskData } from '../types/api';

interface TaskCardMenuProps {
  task: TaskData;
  busy: boolean;
  onToggleMonitor: (task: TaskData) => void;
  onRefreshRoomInfo: (task: TaskData) => void;
  onOpenSettings: (task: TaskData) => void;
  onRemoveImmediate: (task: TaskData) => void;
}

export function TaskCardMenu({
  task,
  busy,
  onToggleMonitor,
  onRefreshRoomInfo,
  onOpenSettings,
  onRemoveImmediate,
}: TaskCardMenuProps) {
  const [open, setOpen] = useState(false);
  const [step2Open, setStep2Open] = useState(false);
  const [step3Open, setStep3Open] = useState(false);
  const [flyoutLeft, setFlyoutLeft] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const menuId = useId();

  useEffect(() => {
    if (!open) {
      setStep2Open(false);
      setStep3Open(false);
      return;
    }
    const onPointerDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const handleToggleOpen = () => {
    setOpen((prev) => {
      const next = !prev;
      if (next && rootRef.current) {
        const rect = rootRef.current.getBoundingClientRect();
        // Need ~240px on the right for level 2 + level 3 flyouts; otherwise flip left
        setFlyoutLeft(window.innerWidth - rect.right < 250);
      }
      return next;
    });
  };

  const { user_info: user, task_status: st } = task;
  const isMonitored = st.monitor_enabled;

  const panelStyle = {
    background: 'var(--bg-elevated)',
    borderColor: 'var(--border-strong)',
    boxShadow: 'var(--shadow-modal)',
  };

  const flyoutPositionClass = flyoutLeft
    ? 'right-full pr-1'
    : 'left-full pl-1';

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        disabled={busy}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        aria-label={`${user.name} 更多操作`}
        title="更多操作"
        onClick={handleToggleOpen}
        className="flex h-7 w-7 items-center justify-center rounded transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
        style={{ color: 'var(--text-secondary)' }}
      >
        <MoreHorizontal aria-hidden="true" className="h-4 w-4" />
      </button>

      {open && (
        <div
          id={menuId}
          role="menu"
          className="absolute right-0 bottom-full z-40 mb-1.5 w-44 rounded-lg border p-1"
          style={panelStyle}
        >
          {/* 1. 停止監控 / 啟動監控 */}
          <button
            type="button"
            role="menuitem"
            disabled={busy}
            onClick={() => {
              setOpen(false);
              onToggleMonitor(task);
            }}
            className="flex w-full items-center gap-2 rounded px-2.5 py-2 text-left text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-primary)' }}
          >
            {isMonitored ? (
              <>
                <Square aria-hidden="true" className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
                <span>停止監控</span>
              </>
            ) : (
              <>
                <Play aria-hidden="true" className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--ok)' }} />
                <span>啟動監控</span>
              </>
            )}
          </button>

          {/* 2. 刷新直播資訊 */}
          <button
            type="button"
            role="menuitem"
            disabled={busy}
            onClick={() => {
              setOpen(false);
              onRefreshRoomInfo(task);
            }}
            className="flex w-full items-center gap-2 rounded px-2.5 py-2 text-left text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-primary)' }}
          >
            <RefreshCw aria-hidden="true" className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            <span>刷新直播資訊</span>
          </button>

          {/* 3. 房間設定 */}
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOpen(false);
              onOpenSettings(task);
            }}
            className="flex w-full items-center gap-2 rounded px-2.5 py-2 text-left text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-primary)' }}
          >
            <Settings2 aria-hidden="true" className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            <span>房間設定</span>
          </button>

          <div className="my-1 border-t" style={{ borderColor: 'var(--border-subtle)' }} />

          {/* 4. 3-level horizontal cascade: 刪除房間 > 確定嗎？ > 刪除 */}
          <div
            className="relative"
            onMouseEnter={() => setStep2Open(true)}
            onMouseLeave={() => {
              setStep2Open(false);
              setStep3Open(false);
            }}
          >
            <button
              type="button"
              role="menuitem"
              aria-haspopup="menu"
              aria-expanded={step2Open}
              onClick={() => setStep2Open((v) => !v)}
              className="flex w-full items-center justify-between gap-2 rounded px-2.5 py-2 text-left text-xs font-medium transition-colors"
              style={{
                background: step2Open ? 'var(--bg-hover)' : 'transparent',
                color: 'var(--text-primary)',
              }}
            >
              <span className="flex items-center gap-2">
                <Trash2 aria-hidden="true" className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
                <span>刪除房間</span>
              </span>
              <ChevronRight aria-hidden="true" className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            </button>

            {step2Open && (
              <div className={`absolute top-1/2 z-50 -translate-y-1/2 ${flyoutPositionClass}`}>
                <div
                  role="menu"
                  className="relative w-28 rounded-lg border p-1"
                  style={panelStyle}
                  onMouseEnter={() => setStep3Open(true)}
                  onMouseLeave={() => setStep3Open(false)}
                >
                  <button
                    type="button"
                    role="menuitem"
                    aria-haspopup="menu"
                    aria-expanded={step3Open}
                    onClick={() => setStep3Open((v) => !v)}
                    className="flex w-full items-center justify-between gap-2 rounded px-2.5 py-2 text-left text-xs font-medium transition-colors"
                    style={{
                      background: step3Open ? 'var(--bg-hover)' : 'transparent',
                      color: 'var(--text-primary)',
                    }}
                  >
                    <span>確定嗎？</span>
                    <ChevronRight aria-hidden="true" className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
                  </button>

                  {step3Open && (
                    <div className={`absolute top-1/2 z-50 -translate-y-1/2 ${flyoutPositionClass}`}>
                      <div role="menu" className="w-24 rounded-lg border p-1" style={panelStyle}>
                        <button
                          type="button"
                          role="menuitem"
                          disabled={busy}
                          onClick={() => {
                            setOpen(false);
                            setStep2Open(false);
                            setStep3Open(false);
                            onRemoveImmediate(task);
                          }}
                          className="flex w-full items-center gap-2 rounded px-2.5 py-2 text-left text-xs font-medium transition-colors hover:bg-[var(--danger-soft)] hover:text-[var(--danger)] disabled:opacity-50"
                          style={{ color: 'var(--text-primary)' }}
                        >
                          <Trash2 aria-hidden="true" className="h-3.5 w-3.5 shrink-0" />
                          <span>刪除</span>
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
