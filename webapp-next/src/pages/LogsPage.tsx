import { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { FileText, FolderOpen, Pause, Radio, RefreshCw, SlidersHorizontal } from 'lucide-react';
import { api } from '../api/client';
import { useToast } from '../context/ToastContext';
import { formatBytes } from '../lib/format';
import type { LogEntry, LogFileInfo } from '../types/api';

const LEVEL_BUTTONS = [
  { key: 'ALL', label: '全部' },
  { key: 'INFO', label: 'INFO+' },
  { key: 'WARNING', label: 'WARNING+' },
  { key: 'ERROR', label: 'ERROR' },
] as const;

const LINE_OPTIONS = [200, 300, 500, 1000] as const;

export function LogsPage() {
  const { notify } = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const initialFile = searchParams.get('file') || '';
  const initialLevel = (searchParams.get('level') || 'INFO').toUpperCase();
  const initialQ = searchParams.get('q') || '';

  const [files, setFiles] = useState<LogFileInfo[]>([]);
  const [selectedFile, setSelectedFile] = useState(initialFile);
  const [level, setLevel] = useState<string>(
    LEVEL_BUTTONS.some((b) => b.key === initialLevel) ? initialLevel : 'INFO'
  );
  const [lines, setLines] = useState<number>(300);
  const [query, setQuery] = useState(initialQ);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [autoScroll, setAutoScroll] = useState(true);
  const [filtersOpen, setFiltersOpen] = useState(false);

  const [entries, setEntries] = useState<LogEntry[]>([]);
  const [meta, setMeta] = useState<{
    file: string;
    size: number;
    total: number;
    updatedAt: string;
    crossFile: boolean;
    filesScanned: number;
    matchedFiles: string[];
  }>({
    file: '',
    size: 0,
    total: 0,
    updatedAt: '',
    crossFile: false,
    filesScanned: 0,
    matchedFiles: [],
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [openingMode, setOpeningMode] = useState<'file' | 'folder' | null>(null);

  const boxRef = useRef<HTMLDivElement>(null);
  const lastKeyRef = useRef('');
  const reqSeqRef = useRef(0);

  useEffect(() => {
    const qParam = searchParams.get('q') ?? '';
    const lParam = (searchParams.get('level') || 'INFO').toUpperCase();
    const fParam = searchParams.get('file') ?? '';
    setQuery(qParam);
    setLevel(LEVEL_BUTTONS.some((b) => b.key === lParam) ? lParam : 'INFO');
    setSelectedFile(fParam);
  }, [searchParams]);

  const loadFiles = useCallback(async () => {
    try {
      const res = await api.getLogFiles(30);
      setFiles(res.files);
      setSelectedFile((prev) => {
        if (!prev) return '';
        if (res.files.some((f) => f.name === prev)) return prev;
        return '';
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : '讀取日誌清單失敗');
    }
  }, []);

  const fetchTail = useCallback(
    async (forceRender = false) => {
      const seq = ++reqSeqRef.current;
      try {
        const res = await api.getLogTail({
          file: selectedFile || undefined,
          lines,
          level,
          q: query.trim() || undefined,
        });
        if (seq !== reqSeqRef.current) return;
        const list = res.entries ?? [];
        const key = `${res.cross_file ? 'auto' : res.file}|${res.size}|${list.length}|${list.length ? list[0].ts : ''}|${list.length ? list[list.length - 1].ts : ''}`;
        if (forceRender || key !== lastKeyRef.current) {
          lastKeyRef.current = key;
          setEntries(list);
        }
        setMeta({
          file: res.file || '-',
          size: res.size || 0,
          total: res.total_returned || list.length,
          updatedAt: new Date().toLocaleTimeString('zh-TW', { hour12: false }),
          crossFile: Boolean(res.cross_file),
          filesScanned: res.files_scanned ?? 0,
          matchedFiles: res.matched_files ?? [],
        });
        setError('');
      } catch (err) {
        if (seq !== reqSeqRef.current) return;
        setError(err instanceof Error ? err.message : '無法載入日誌');
      } finally {
        if (seq === reqSeqRef.current) {
          setLoading(false);
        }
      }
    },
    [selectedFile, lines, level, query]
  );

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  useEffect(() => {
    lastKeyRef.current = '';
    void fetchTail(true);
  }, [fetchTail]);

  useEffect(() => {
    if (!autoRefresh) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void fetchTail(false);
      }
    }, 2000);
    return () => window.clearInterval(timer);
  }, [autoRefresh, fetchTail]);

  useEffect(() => {
    if (!autoScroll) return;
    const el = boxRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [entries, autoScroll]);

  const syncUrlParams = (next: { q?: string; level?: string; file?: string }) => {
    const p = new URLSearchParams();
    const qVal = next.q !== undefined ? next.q : query;
    const lVal = next.level !== undefined ? next.level : level;
    const fVal = next.file !== undefined ? next.file : selectedFile;
    if (qVal.trim()) p.set('q', qVal.trim());
    if (lVal && lVal !== 'INFO') p.set('level', lVal);
    if (fVal) p.set('file', fVal);
    setSearchParams(p, { replace: true });
  };

  const handleToggleAutoScroll = () => {
    setAutoScroll((prev) => {
      const next = !prev;
      if (next && boxRef.current) {
        boxRef.current.scrollTop = boxRef.current.scrollHeight;
      }
      return next;
    });
  };

  const handleManualScroll = () => {
    const el = boxRef.current;
    if (!el) return;
    const dist = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (dist > 48 && autoScroll) {
      setAutoScroll(false);
    }
  };

  const activeLogFile = selectedFile || (meta.file && meta.file !== '-' ? meta.file : '');

  const handleOpenLocal = async (mode: 'file' | 'folder') => {
    setOpeningMode(mode);
    try {
      const targetFile = mode === 'file' ? activeLogFile || undefined : selectedFile || undefined;
      const res = await api.openLocalLog({ mode, file: targetFile });
      if (mode === 'file') {
        notify(`已開啟日誌檔：${res.file || '最新日誌'}`, 'success');
      } else {
        notify(
          res.file ? `已開啟日誌資料夾並定位至 ${res.file}` : '已開啟日誌資料夾',
          'success'
        );
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : '開啟本機日誌失敗', 'error');
    } finally {
      setOpeningMode(null);
    }
  };

  const hasActiveFilters = Boolean(selectedFile) || level !== 'INFO' || lines !== 300 || !autoScroll;

  const controlStyle = {
    background: 'var(--bg-surface)',
    borderColor: 'var(--border-strong)',
    color: 'var(--text-primary)',
  };

  return (
    <div className="flex h-[calc(100dvh-var(--mobile-nav-height)-var(--safe-bottom)-4.75rem)] min-h-[20rem] flex-col gap-2 md:h-[calc(100dvh-5.5rem)] md:min-h-[28rem] md:gap-2.5">
      <h1 className="visually-hidden">即時日誌</h1>

      {/* Compact single-row toolbar matching original blrec log-viewer */}
      <search
        aria-label="日誌過濾條件"
        className="flex flex-wrap items-center gap-1.5 rounded-lg border px-2.5 py-2 text-[13px]"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <label htmlFor="blv-file" className="visually-hidden">
          選擇日誌檔
        </label>
        <select
          id="blv-file"
          value={selectedFile}
          onChange={(e) => {
            setSelectedFile(e.target.value);
            syncUrlParams({ file: e.target.value });
          }}
          title="選擇日誌檔"
          className={`${filtersOpen ? '' : 'hidden'} font-mono-num order-5 h-10 w-full rounded border px-2 text-[13px] md:order-1 md:inline-block md:h-8 md:w-auto md:max-w-[14rem] md:min-w-[9.5rem]`}
          style={controlStyle}
        >
          <option value="">自動跨檔（最近 {lines} 筆）</option>
          {files.map((f, idx) => (
            <option key={f.name} value={f.name}>
              {f.name} ({formatBytes(f.size)}){idx === 0 ? ' [最新]' : ''}
            </option>
          ))}
        </select>

        {/* Segmented Level Filter */}
        <div
          role="group"
          aria-label="日誌等級"
          className={`${filtersOpen ? 'grid' : 'hidden'} order-6 w-full grid-cols-4 overflow-hidden rounded border md:order-2 md:inline-flex md:w-auto`}
          style={{ borderColor: 'var(--border-strong)' }}
        >
          {LEVEL_BUTTONS.map((btn, idx) => {
            const active = level === btn.key;
            return (
              <button
                key={btn.key}
                type="button"
                aria-pressed={active}
                onClick={() => {
                  setLevel(btn.key);
                  syncUrlParams({ level: btn.key });
                }}
                className="h-9 px-1.5 text-xs font-medium transition-colors md:h-8 md:px-2.5 md:text-[13px]"
                style={{
                  borderRight:
                    idx < LEVEL_BUTTONS.length - 1 ? '1px solid var(--border-strong)' : 'none',
                  background: active ? 'var(--primary-btn)' : 'var(--bg-surface)',
                  color: active ? 'var(--primary-btn-text)' : 'var(--text-secondary)',
                }}
              >
                {btn.label}
              </button>
            );
          })}
        </div>

        <label htmlFor="blv-search" className="visually-hidden">
          搜尋房間號或關鍵字
        </label>
        <input
          id="blv-search"
          type="search"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            syncUrlParams({ q: e.target.value });
          }}
          placeholder="搜尋房間號或關鍵字..."
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className="order-1 h-10 min-w-0 flex-1 rounded border px-2.5 text-[13px] md:order-3 md:h-8 md:w-40 md:flex-none"
          style={controlStyle}
        />

        <button
          type="button"
          aria-expanded={filtersOpen}
          onClick={() => setFiltersOpen((v) => !v)}
          className="order-2 inline-flex h-10 shrink-0 items-center gap-1 rounded border px-2.5 text-[13px] font-medium transition-colors md:hidden"
          style={{
            borderColor: filtersOpen || hasActiveFilters ? 'var(--accent-strong)' : 'var(--border-strong)',
            background: filtersOpen || hasActiveFilters ? 'var(--accent-soft)' : 'var(--bg-surface)',
            color: filtersOpen || hasActiveFilters ? 'var(--accent)' : 'var(--text-primary)',
          }}
        >
          <SlidersHorizontal aria-hidden="true" className="h-3.5 w-3.5" />
          <span>篩選</span>
          {hasActiveFilters && (
            <span
              aria-hidden="true"
              className="h-1.5 w-1.5 rounded-full"
              style={{ background: 'var(--accent-strong)' }}
            />
          )}
        </button>

        <label htmlFor="blv-lines" className="visually-hidden">
          顯示筆數
        </label>
        <select
          id="blv-lines"
          value={lines}
          onChange={(e) => setLines(Number(e.target.value))}
          title="顯示筆數"
          className={`${filtersOpen ? '' : 'hidden'} order-7 h-10 min-w-0 flex-1 basis-[calc(50%-0.25rem)] rounded border px-2 text-[13px] md:order-4 md:inline-block md:h-8 md:flex-none md:basis-auto`}
          style={controlStyle}
        >
          {LINE_OPTIONS.map((n) => (
            <option key={n} value={n}>
              最近 {n} 筆
            </option>
          ))}
        </select>

        <div className="hidden md:order-5 md:block md:flex-1" />

        <button
          type="button"
          aria-pressed={autoRefresh}
          onClick={() => setAutoRefresh((v) => !v)}
          className="order-3 inline-flex h-10 shrink-0 items-center gap-1.5 rounded border px-2.5 text-[13px] font-medium transition-colors md:order-6 md:h-8"
          style={{
            borderColor: autoRefresh ? 'var(--ok)' : 'var(--border-strong)',
            background: autoRefresh ? 'var(--ok-soft)' : 'var(--bg-surface)',
            color: autoRefresh ? 'var(--ok)' : 'var(--text-secondary)',
          }}
        >
          {autoRefresh ? (
            <>
              <Radio aria-hidden="true" className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">即時更新中</span>
            </>
          ) : (
            <>
              <Pause aria-hidden="true" className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">已暫停</span>
            </>
          )}
        </button>

        <button
          type="button"
          aria-pressed={autoScroll}
          onClick={handleToggleAutoScroll}
          className={`${filtersOpen ? 'inline-flex' : 'hidden'} order-8 h-10 min-w-0 flex-1 basis-[calc(50%-0.25rem)] items-center justify-center rounded border px-2.5 text-[13px] font-medium transition-colors md:order-7 md:inline-flex md:h-8 md:flex-none md:basis-auto`}
          style={{
            borderColor: autoScroll ? 'var(--border-strong)' : 'var(--border-subtle)',
            background: autoScroll ? 'var(--bg-hover)' : 'var(--bg-surface)',
            color: autoScroll ? 'var(--text-primary)' : 'var(--text-muted)',
          }}
        >
          自動捲底
        </button>

        <button
          type="button"
          onClick={() => {
            lastKeyRef.current = '';
            void loadFiles().then(() => fetchTail(true));
          }}
          className="order-4 inline-flex h-10 shrink-0 items-center gap-1 rounded border px-2.5 text-[13px] font-medium transition-colors hover:bg-[var(--bg-hover)] md:order-8 md:h-8"
          style={controlStyle}
        >
          <RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">立即重整</span>
        </button>

        <button
          type="button"
          disabled={openingMode !== null}
          onClick={() => void handleOpenLocal('file')}
          title={
            activeLogFile
              ? `以本機預設程式開啟 ${activeLogFile}`
              : '以本機預設程式開啟最新日誌檔'
          }
          className={`${filtersOpen ? 'inline-flex' : 'hidden'} order-9 h-10 min-w-0 flex-1 basis-[calc(50%-0.25rem)] items-center justify-center gap-1 rounded border px-2.5 text-[13px] font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 md:order-9 md:inline-flex md:h-8 md:flex-none md:basis-auto`}
          style={controlStyle}
        >
          <FileText aria-hidden="true" className="h-3.5 w-3.5" />
          <span>開啟檔案</span>
        </button>

        <button
          type="button"
          disabled={openingMode !== null}
          onClick={() => void handleOpenLocal('folder')}
          title={
            selectedFile
              ? `在檔案總管開啟日誌資料夾並選取 ${selectedFile}`
              : '在檔案總管開啟本機日誌資料夾'
          }
          className={`${filtersOpen ? 'inline-flex' : 'hidden'} order-10 h-10 min-w-0 flex-1 basis-[calc(50%-0.25rem)] items-center justify-center gap-1 rounded border px-2.5 text-[13px] font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 md:order-10 md:inline-flex md:h-8 md:flex-none md:basis-auto`}
          style={controlStyle}
        >
          <FolderOpen aria-hidden="true" className="h-3.5 w-3.5" />
          <span>開啟資料夾</span>
        </button>
      </search>

      {/* Dark terminal log output matching original log-viewer.js */}
      <div
        ref={boxRef}
        onScroll={handleManualScroll}
        tabIndex={0}
        role="region"
        aria-label="日誌內容"
        className="blv-box scroller min-h-0 flex-1 overflow-auto"
      >
        {error ? (
          <div role="alert" className="py-8 text-center" style={{ color: '#fca5a5' }}>
            無法載入日誌（{error}）
          </div>
        ) : loading && entries.length === 0 ? (
          <div className="py-8 text-center" style={{ color: '#8c96a6' }}>
            載入日誌中...
          </div>
        ) : entries.length === 0 ? (
          <div className="py-8 text-center" style={{ color: '#8c96a6' }}>
            目前篩選條件下沒有符合的日誌紀錄
          </div>
        ) : (
          entries.map((e, idx) => {
            const lvl = e.level || 'INFO';
            return (
              <div key={`${e.ts}-${idx}`} className={`blv-row blv-row-${lvl} min-w-0`}>
                {e.ts && <span className="blv-ts">{e.ts}</span>}
                <span className={`blv-lvl blv-lvl-${lvl}`}>{lvl}</span>
                {e.room_id && (
                  <button
                    type="button"
                    className="blv-room"
                    title={`篩選房間 ${e.room_id}`}
                    onClick={() => {
                      setQuery(e.room_id);
                      syncUrlParams({ q: e.room_id });
                    }}
                  >
                    {e.room_id}
                  </button>
                )}
                <span className="blv-msg min-w-0 break-words">{e.text}</span>
              </div>
            );
          })
        )}
      </div>

      {/* Compact footer bar: ultra-slim single line on mobile, full details on desktop */}
      <div
        className="flex items-center justify-between gap-2 px-1 text-[11px] leading-tight md:flex-wrap md:text-xs"
        style={{ color: 'var(--text-muted)' }}
      >
        <span className="font-mono-num min-w-0 truncate md:hidden">
          {error
            ? `讀取失敗：${error}`
            : meta.crossFile
              ? `跨檔 ${meta.filesScanned} 檔 · ${meta.total} 筆`
              : meta.file
                ? `${meta.total} 筆 · ${formatBytes(meta.size)}`
                : '準備就緒'}
        </span>
        <span className="font-mono-num hidden min-w-0 break-all md:inline">
          {error
            ? `讀取失敗：${error}`
            : meta.crossFile
              ? `跨檔搜尋（掃描 ${meta.filesScanned} 檔${meta.matchedFiles.length > 0 ? `，命中 ${meta.matchedFiles.length} 檔：${meta.matchedFiles[0]}${meta.matchedFiles.length > 1 ? ' 等' : ''}` : ''}）｜顯示 ${meta.total} 筆`
              : meta.file
                ? `檔案：${meta.file}（${formatBytes(meta.size)}）｜顯示 ${meta.total} 筆`
                : '準備就緒'}
        </span>
        {meta.updatedAt && (
          <>
            <span className="font-mono-num shrink-0 md:hidden">{meta.updatedAt}</span>
            <span className="font-mono-num hidden shrink-0 md:inline">
              最後更新：{meta.updatedAt}
            </span>
          </>
        )}
      </div>
    </div>
  );
}
