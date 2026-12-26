import { useEffect, useId, useRef, useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  History,
  Info,
  Moon,
  MoreVertical,
  Power,
  Radio,
  RotateCw,
  ScrollText,
  Settings,
  Sun,
  WifiOff,
} from 'lucide-react';
import { api } from '../api/client';
import { useLiveMonitor, type AlertItem } from '../context/LiveMonitorContext';
import { useTheme } from '../context/ThemeContext';
import { useToast } from '../context/ToastContext';
import { formatPercent, formatRate } from '../lib/format';
import { Modal } from './Modal';

const NAV_ITEMS = [
  { to: '/tasks', label: '盯台總覽', shortLabel: '總覽', icon: Radio },
  { to: '/history', label: '錄製歷史', shortLabel: '歷史', icon: History },
  { to: '/logs', label: '即時日誌', shortLabel: '日誌', icon: ScrollText },
  { to: '/settings', label: '系統設定', shortLabel: '設定', icon: Settings },
  { to: '/about', label: '關於', shortLabel: '關於', icon: Info },
] as const;

export function Layout() {
  const {
    appStatus,
    alerts,
    unreadAlertCount,
    hasUnreadErrorAlert,
    seenAlertIds,
    connected,
    recordingCount,
    postprocessingCount,
    totalRecRate,
    tasks,
    markAllAlertsRead,
    clearAllAlerts,
  } = useLiveMonitor();
  const { theme, toggleTheme } = useTheme();
  const { notify } = useToast();
  const location = useLocation();
  const navigate = useNavigate();

  const menuId = useId();
  const alertMenuId = useId();
  const [menuOpen, setMenuOpen] = useState(false);
  const [alertOpen, setAlertOpen] = useState(false);
  const [openedUnreadIds, setOpenedUnreadIds] = useState<Set<string>>(() => new Set());
  const [confirmAction, setConfirmAction] = useState<'restart' | 'exit' | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [updateBadge, setUpdateBadge] = useState<'none' | 'available' | 'scheduled'>('none');
  const menuRef = useRef<HTMLDivElement>(null);
  const alertRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const applyBadge = (status: { scheduled?: boolean; update_available?: boolean }) => {
      if (status.scheduled) {
        setUpdateBadge('scheduled');
      } else if (status.update_available) {
        setUpdateBadge('available');
      } else {
        setUpdateBadge('none');
      }
    };

    const onUpdateStatusEvent = (ev: Event) => {
      const detail = (ev as CustomEvent<{ scheduled?: boolean; update_available?: boolean }>).detail;
      if (detail) applyBadge(detail);
    };
    window.addEventListener('blrec:update-status', onUpdateStatusEvent);

    let cancelled = false;
    api
      .getUpdateStatus()
      .then((status) => {
        if (!cancelled) applyBadge(status);
      })
      .catch(() => {
        // silently ignore transient errors
      });
    return () => {
      cancelled = true;
      window.removeEventListener('blrec:update-status', onUpdateStatusEvent);
    };
  }, [connected]);

  useEffect(() => {
    if (!menuOpen && !alertOpen) return;
    const onPointerDown = (e: PointerEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
      if (alertRef.current && !alertRef.current.contains(e.target as Node)) {
        setAlertOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setMenuOpen(false);
        setAlertOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [menuOpen, alertOpen]);

  useEffect(() => {
    const p = location.pathname;
    if (p.startsWith('/tasks/')) {
      const rid = p.split('/')[2] || '';
      document.title = `房間 ${rid} | blrec`;
    } else if (p.startsWith('/history/streamer/')) {
      const rid = p.split('/')[3] || '';
      document.title = `主播歷史 #${rid} | blrec`;
    } else if (p.startsWith('/history')) {
      document.title = '錄製歷史 | blrec';
    } else if (p.startsWith('/inspector')) {
      document.title = '影片體檢與比對 | blrec';
    } else if (p.startsWith('/logs')) {
      document.title = '即時日誌 | blrec';
    } else if (p.startsWith('/settings')) {
      document.title = '系統設定 | blrec';
    } else if (p.startsWith('/about')) {
      document.title = '關於 | blrec';
    } else {
      document.title =
        recordingCount > 0 ? `(${recordingCount} 錄製中) 盯台總覽 | blrec` : '盯台總覽 | blrec';
    }
  }, [location.pathname, recordingCount]);

  const jumpToAlertLog = (item: AlertItem) => {
    setAlertOpen(false);
    const params = new URLSearchParams();
    params.set('level', 'WARNING');
    if (item.room_id) {
      params.set('q', item.room_id);
    } else {
      const snippet = item.text.slice(0, 24).trim();
      if (snippet) params.set('q', snippet);
    }
    navigate(`/logs?${params.toString()}`);
  };

  const handleConfirmAppAction = async () => {
    if (!confirmAction) return;
    setActionBusy(true);
    try {
      if (confirmAction === 'restart') {
        await api.restartApp();
        notify('已送出重新啟動指令，系統將在數秒內恢復連線。', 'success');
      } else {
        await api.exitApp();
        notify('已送出結束程式指令。', 'warning');
      }
      setConfirmAction(null);
    } catch (err) {
      notify(err instanceof Error ? err.message : '執行失敗', 'error');
    } finally {
      setActionBusy(false);
    }
  };

  const handleToggleAlertPopover = () => {
    if (!alertOpen) {
      const newlyUnread = new Set(alerts.filter((a) => !seenAlertIds.has(a.id)).map((a) => a.id));
      setOpenedUnreadIds(newlyUnread);
      markAllAlertsRead();
      setAlertOpen(true);
      setMenuOpen(false);
    } else {
      setAlertOpen(false);
      setOpenedUnreadIds(new Set());
    }
  };

  return (
    <div className="flex min-h-dvh flex-col">
      <a href="#main-content" className="skip-link visually-hidden">
        跳至主內容
      </a>

      <header
        className="sticky top-0 z-30 border-b pt-[var(--safe-top)]"
        style={{
          borderColor: 'var(--border-subtle)',
          background: 'var(--bg-surface)',
        }}
      >
        <div className="mx-auto flex max-w-[1680px] items-center justify-between gap-2 px-3 py-1.5 md:flex-wrap md:gap-x-4 md:gap-y-2 md:px-4 md:py-2">
          {/* Left: Brand + Navigation */}
          <div className="flex min-w-0 items-center gap-2.5 md:gap-5">
            <NavLink
              to="/tasks"
              className="flex shrink-0 items-center gap-2 text-[17px] font-bold tracking-tight no-underline"
              style={{ color: 'var(--text-primary)' }}
            >
              <span
                className="h-2.5 w-2.5 rounded-full"
                style={{
                  background: recordingCount > 0 ? 'var(--live)' : 'var(--text-muted)',
                }}
              />
              <span>blrec</span>
            </NavLink>

            <nav aria-label="主導覽" className="hidden items-center gap-1 md:flex">
              {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
                <NavLink
                  key={to}
                  to={to}
                  aria-label={label}
                  className={({ isActive }) =>
                    `flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-[15px] font-medium no-underline transition-colors ${
                      isActive
                        ? 'bg-[var(--bg-hover)] text-[var(--text-primary)]'
                        : 'text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]'
                    }`
                  }
                >
                  <span className="relative inline-flex shrink-0">
                    <Icon aria-hidden="true" className="h-4 w-4 shrink-0" />
                    {to === '/about' && updateBadge !== 'none' && (
                      <span
                        aria-hidden="true"
                        className="absolute -top-0.5 -right-0.5 h-2 w-2 rounded-full"
                        style={{
                          background: updateBadge === 'scheduled' ? 'var(--warn)' : 'var(--live)',
                        }}
                      />
                    )}
                  </span>
                  <span className="hidden sm:inline">{label}</span>
                </NavLink>
              ))}
            </nav>
          </div>

          {/* Right: Clean Telemetry Numbers + Alerts Popover + Theme + App Menu */}
          <div className="flex shrink-0 items-center gap-1.5 sm:gap-2.5 md:flex-wrap md:gap-3">
            {!connected && (
              <span
                role="status"
                title="連線中斷"
                aria-label="連線中斷"
                className="flex shrink-0 items-center gap-1 text-xs font-semibold md:text-[13px]"
                style={{ color: 'var(--danger)' }}
              >
                <WifiOff aria-hidden="true" className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">連線中斷</span>
              </span>
            )}

            <div className="flex items-center gap-x-2.5 text-xs sm:gap-x-3 md:flex-wrap md:gap-x-4 md:gap-y-1 md:text-[13px]">
              <div className="flex items-center gap-1 sm:gap-1.5" title="錄製中台數 / 總房間數">
                <span style={{ color: 'var(--text-muted)' }}>錄製</span>
                <span
                  className="font-mono-num font-semibold"
                  style={{
                    color: recordingCount > 0 ? 'var(--live)' : 'var(--text-primary)',
                  }}
                >
                  {recordingCount}/{tasks.length}
                </span>
              </div>

              <div className="hidden items-center gap-1.5 sm:flex" title="後處理中台數">
                <span style={{ color: 'var(--text-muted)' }}>後處理</span>
                <span
                  className="font-mono-num font-semibold"
                  style={{
                    color: postprocessingCount > 0 ? 'var(--warn)' : 'var(--text-primary)',
                  }}
                >
                  {postprocessingCount}
                </span>
              </div>

              <div className="flex items-center gap-1.5" title="所有任務總寫入速度">
                <span className="hidden md:inline" style={{ color: 'var(--text-muted)' }}>
                  總寫入
                </span>
                <span className="font-mono-num font-semibold">
                  {formatRate(totalRecRate)}
                </span>
              </div>

              <div className="hidden items-center gap-1.5 lg:flex" title="程式 CPU 使用率">
                <span style={{ color: 'var(--text-muted)' }}>CPU</span>
                <span className="font-mono-num font-medium">
                  {appStatus ? formatPercent(appStatus.cpu_percent) : '—'}
                </span>
              </div>

              <div className="hidden items-center gap-1.5 lg:flex" title="程式記憶體使用率">
                <span style={{ color: 'var(--text-muted)' }}>記憶體</span>
                <span className="font-mono-num font-medium">
                  {appStatus ? formatPercent(appStatus.memory_percent) : '—'}
                </span>
              </div>
            </div>

            <div className="flex items-center gap-0.5 md:gap-1">
              {/* Subtle Recent Warnings/Errors Trigger (replaces obstructive top banner) */}
              <div ref={alertRef} className="relative">
                <button
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={alertOpen}
                  aria-controls={alertMenuId}
                  aria-label={
                    unreadAlertCount > 0
                      ? `有 ${unreadAlertCount} 筆未讀警告或錯誤`
                      : `近期警告與錯誤（皆已讀，共 ${alerts.length} 筆）`
                  }
                  title={
                    unreadAlertCount > 0
                      ? `有 ${unreadAlertCount} 筆新的警告或錯誤，點擊查看並標記已讀`
                      : '查看近期警告與錯誤（目前無未讀項目）'
                  }
                  onClick={handleToggleAlertPopover}
                  className="flex h-10 items-center justify-center gap-1 rounded-md px-2.5 text-[13px] font-medium transition-colors hover:bg-[var(--bg-hover)] md:h-8 md:px-2"
                  style={{
                    color:
                      unreadAlertCount === 0
                        ? 'var(--text-muted)'
                        : hasUnreadErrorAlert
                          ? 'var(--danger)'
                          : 'var(--warn)',
                  }}
                >
                  <AlertTriangle aria-hidden="true" className="h-4 w-4" />
                  {unreadAlertCount > 0 && (
                    <span className="font-mono-num font-semibold">{unreadAlertCount}</span>
                  )}
                </button>

                {alertOpen && (
                  <div
                    aria-hidden="true"
                    onClick={() => setAlertOpen(false)}
                    className="fixed inset-0 z-30 bg-black/35 md:hidden"
                  />
                )}
                {alertOpen && (
                  <div
                    id={alertMenuId}
                    role="dialog"
                    aria-label="近期警告與錯誤"
                    className="fixed inset-x-3 top-[calc(var(--safe-top)+3.75rem)] z-40 flex max-h-[68dvh] flex-col overflow-hidden rounded-lg border p-2.5 md:absolute md:inset-x-auto md:top-auto md:right-0 md:mt-1.5 md:max-h-none md:w-[min(92vw,28rem)]"
                    style={{
                      background: 'var(--bg-elevated)',
                      borderColor: 'var(--border-strong)',
                      boxShadow: 'var(--shadow-modal)',
                    }}
                  >
                    <div
                      className="mb-2 flex shrink-0 items-center justify-between border-b pb-2"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <span className="text-xs font-semibold">
                        近期警告與錯誤 ({alerts.length})
                      </span>
                      <div className="flex items-center gap-2.5 text-xs">
                        {alerts.length > 0 && (
                          <button
                            type="button"
                            onClick={() => {
                              clearAllAlerts();
                              setOpenedUnreadIds(new Set());
                            }}
                            className="hover:underline"
                            style={{ color: 'var(--text-muted)' }}
                          >
                            清空清單
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => {
                            setAlertOpen(false);
                            navigate('/logs?level=WARNING');
                          }}
                          className="font-medium hover:underline"
                          style={{ color: 'var(--text-primary)' }}
                        >
                          開啟日誌頁
                        </button>
                      </div>
                    </div>

                    {alerts.length === 0 ? (
                      <div className="py-6 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
                        目前沒有未處理的警告或錯誤紀錄。
                      </div>
                    ) : (
                      <ul className="scroller m-0 min-h-0 flex-1 list-none space-y-1 overflow-y-auto p-0 md:max-h-72">
                        {alerts.map((item) => {
                          const err = item.level === 'ERROR' || item.level === 'CRITICAL';
                          const isFresh = openedUnreadIds.has(item.id);
                          return (
                            <li key={item.id}>
                              <button
                                type="button"
                                onClick={() => jumpToAlertLog(item)}
                                className="flex w-full items-start gap-2 rounded px-2 py-1.5 text-left text-xs transition-colors hover:bg-[var(--bg-hover)]"
                                style={{ opacity: isFresh ? 1 : 0.72 }}
                              >
                                <span
                                  className="font-mono-num shrink-0 font-semibold"
                                  style={{ color: err ? 'var(--danger)' : 'var(--warn)' }}
                                >
                                  {item.level === 'WARNING' ? 'WARN' : item.level}
                                </span>
                                <span
                                  className="font-mono-num shrink-0"
                                  style={{ color: 'var(--text-muted)' }}
                                >
                                  {item.ts ? item.ts.slice(11, 19) : '即時'}
                                </span>
                                <span className="min-w-0 flex-1 break-words">
                                  {isFresh && (
                                    <span
                                      className="mr-1 inline-block rounded px-1 py-px text-[10px] font-semibold align-middle"
                                      style={{
                                        background: err ? 'var(--danger-soft)' : 'var(--warn-soft)',
                                        color: err ? 'var(--danger)' : 'var(--warn)',
                                      }}
                                    >
                                      新
                                    </span>
                                  )}
                                  {item.room_id ? `[${item.room_id}] ` : ''}
                                  {item.text}
                                </span>
                              </button>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </div>
                )}
              </div>

              {/* Theme toggle */}
              <button
                type="button"
                onClick={toggleTheme}
                aria-label={theme === 'dark' ? '切換至淺色主題' : '切換至深色主題'}
                title={theme === 'dark' ? '切換至淺色主題' : '切換至深色主題'}
                className="flex h-10 w-10 items-center justify-center rounded-md transition-colors hover:bg-[var(--bg-hover)] md:h-8 md:w-8"
                style={{ color: 'var(--text-secondary)' }}
              >
                {theme === 'dark' ? (
                  <Sun aria-hidden="true" className="h-4 w-4" />
                ) : (
                  <Moon aria-hidden="true" className="h-4 w-4" />
                )}
              </button>

              {/* App management menu */}
              <div ref={menuRef} className="relative">
                <button
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={menuOpen}
                  aria-controls={menuId}
                  aria-label="應用程式管理選單"
                  onClick={() => {
                    setMenuOpen((v) => !v);
                    setAlertOpen(false);
                  }}
                  className="flex h-10 w-10 items-center justify-center rounded-md transition-colors hover:bg-[var(--bg-hover)] md:h-8 md:w-8"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  <MoreVertical aria-hidden="true" className="h-4 w-4" />
                </button>

                {menuOpen && (
                  <div
                    id={menuId}
                    role="menu"
                    className="absolute right-0 z-40 mt-1.5 w-48 max-w-[calc(100vw-1.5rem)] rounded-lg border p-1.5"
                    style={{
                      background: 'var(--bg-elevated)',
                      borderColor: 'var(--border-strong)',
                      boxShadow: 'var(--shadow-modal)',
                    }}
                  >
                    <div
                      className="mb-1 border-b px-2.5 py-1.5 text-xs lg:hidden"
                      style={{
                        borderColor: 'var(--border-subtle)',
                        color: 'var(--text-secondary)',
                      }}
                    >
                      <div className="flex items-center justify-between">
                        <span>CPU / 記憶體</span>
                        <span className="font-mono-num">
                          {appStatus
                            ? `${formatPercent(appStatus.cpu_percent)} / ${formatPercent(appStatus.memory_percent)}`
                            : '—'}
                        </span>
                      </div>
                    </div>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMenuOpen(false);
                        setConfirmAction('restart');
                      }}
                      className="flex min-h-[44px] w-full items-center gap-2 rounded px-2.5 py-2 text-left text-sm transition-colors hover:bg-[var(--bg-hover)] md:min-h-0"
                    >
                      <RotateCw aria-hidden="true" className="h-4 w-4" style={{ color: 'var(--warn)' }} />
                      重新啟動程式
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMenuOpen(false);
                        setConfirmAction('exit');
                      }}
                      className="flex min-h-[44px] w-full items-center gap-2 rounded px-2.5 py-2 text-left text-sm transition-colors hover:bg-[var(--danger-soft)] md:min-h-0"
                      style={{ color: 'var(--danger)' }}
                    >
                      <Power aria-hidden="true" className="h-4 w-4" />
                      結束程式
                    </button>
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      </header>

      <main id="main-content" className="mx-auto w-full max-w-[1680px] flex-1 px-3 py-3 pb-[calc(var(--mobile-nav-height)+var(--safe-bottom)+1rem)] md:px-4 md:py-4 md:pb-4">
        <Outlet />
      </main>

      <nav
        aria-label="行動版主導覽"
        className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-5 border-t pb-[var(--safe-bottom)] md:hidden"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        {NAV_ITEMS.map(({ to, label, shortLabel, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            aria-label={label}
            className={({ isActive }) =>
              `flex min-h-[var(--mobile-nav-height)] flex-col items-center justify-center gap-0.5 text-[11px] font-medium no-underline transition-colors ${
                isActive ? 'text-[var(--accent-strong)]' : 'text-[var(--text-muted)]'
              }`
            }
          >
            <span className="relative inline-flex shrink-0">
              <Icon aria-hidden="true" className="h-5 w-5 shrink-0" />
              {to === '/about' && updateBadge !== 'none' && (
                <span
                  aria-hidden="true"
                  className="absolute -top-0.5 -right-0.5 h-2 w-2 rounded-full"
                  style={{
                    background: updateBadge === 'scheduled' ? 'var(--warn)' : 'var(--live)',
                  }}
                />
              )}
            </span>
            <span>{shortLabel}</span>
          </NavLink>
        ))}
      </nav>

      <Modal
        open={confirmAction !== null}
        onClose={() => !actionBusy && setConfirmAction(null)}
        title={confirmAction === 'restart' ? '確認重新啟動 blrec？' : '確認結束 blrec？'}
        size="sm"
        footer={
          <>
            <button
              type="button"
              disabled={actionBusy}
              onClick={() => setConfirmAction(null)}
              className="min-h-[44px] flex-1 rounded-md border px-3 py-1.5 text-sm font-medium transition-colors hover:bg-[var(--bg-hover)] md:min-h-0 md:flex-none"
              style={{ borderColor: 'var(--border-strong)' }}
            >
              取消
            </button>
            <button
              type="button"
              disabled={actionBusy}
              onClick={handleConfirmAppAction}
              className="min-h-[44px] flex-1 rounded-md px-3.5 py-1.5 text-sm font-semibold text-white transition-opacity disabled:opacity-60 md:min-h-0 md:flex-none"
              style={{
                background: confirmAction === 'exit' ? 'var(--danger)' : 'var(--warn)',
              }}
            >
              {actionBusy ? '執行中...' : confirmAction === 'restart' ? '確認重啟' : '確認結束'}
            </button>
          </>
        }
      >
        <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>
          {confirmAction === 'restart'
            ? '重新啟動將會中斷所有正在進行中的錄製與後處理任務，並在數秒後重新載入所有房間設定。'
            : '結束程式將會停止所有錄製並關閉本機網頁服務；之後需由本機重新啟動程式。'}
        </p>
      </Modal>
    </div>
  );
}
