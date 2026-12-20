import { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Pause, Radio, RefreshCw } from 'lucide-react';
import { api } from '../api/client';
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

  const controlStyle = {
    background: 'var(--bg-surface)',
    borderColor: 'var(--border-strong)',
    color: 'var(--text-primary)',
  };

  return (
    <div className="flex h-[calc(100dvh-5.5rem)] min-h-[28rem] flex-col gap-2.5">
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
          className="font-mono-num h-8 max-w-[14rem] min-w-[9.5rem] rounded border px-2 text-[13px]"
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
          className="inline-flex overflow-hidden rounded border"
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
                className="h-8 px-2.5 text-[13px] font-medium transition-colors"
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
          className="h-8 w-40 rounded border px-2.5 text-[13px]"
          style={controlStyle}
        />

        <label htmlFor="blv-lines" className="visually-hidden">
          顯示筆數
        </label>
        <select
          id="blv-lines"
          value={lines}
          onChange={(e) => setLines(Number(e.target.value))}
          title="顯示筆數"
          className="h-8 rounded border px-2 text-[13px]"
          style={controlStyle}
        >
          {LINE_OPTIONS.map((n) => (
            <option key={n} value={n}>
              最近 {n} 筆
            </option>
          ))}
        </select>

        <div className="flex-1" />

        <button
          type="button"
          aria-pressed={autoRefresh}
          onClick={() => setAutoRefresh((v) => !v)}
          className="inline-flex h-8 items-center gap-1.5 rounded border px-2.5 text-[13px] font-medium transition-colors"
          style={{
            borderColor: autoRefresh ? 'var(--ok)' : 'var(--border-strong)',
            background: autoRefresh ? 'var(--ok-soft)' : 'var(--bg-surface)',
            color: autoRefresh ? 'var(--ok)' : 'var(--text-secondary)',
          }}
        >
          {autoRefresh ? (
            <>
              <Radio aria-hidden="true" className="h-3.5 w-3.5" />
              即時更新中
            </>
          ) : (
            <>
              <Pause aria-hidden="true" className="h-3.5 w-3.5" />
              已暫停
            </>
          )}
        </button>

        <button
          type="button"
          aria-pressed={autoScroll}
          onClick={handleToggleAutoScroll}
          className="inline-flex h-8 items-center rounded border px-2.5 text-[13px] font-medium transition-colors"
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
          className="inline-flex h-8 items-center gap-1 rounded border px-2.5 text-[13px] font-medium transition-colors hover:bg-[var(--bg-hover)]"
          style={controlStyle}
        >
          <RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />
          立即重整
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
              <div key={`${e.ts}-${idx}`} className={`blv-row blv-row-${lvl}`}>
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
                <span className="blv-msg">{e.text}</span>
              </div>
            );
          })
        )}
      </div>

      {/* Original compact footer bar */}
      <div
        className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs"
        style={{ color: 'var(--text-muted)' }}
      >
        <span className="font-mono-num">
          {error
            ? `讀取失敗：${error}`
            : meta.crossFile
              ? `跨檔搜尋（掃描 ${meta.filesScanned} 檔${meta.matchedFiles.length > 0 ? `，命中 ${meta.matchedFiles.length} 檔：${meta.matchedFiles[0]}${meta.matchedFiles.length > 1 ? ' 等' : ''}` : ''}）｜顯示 ${meta.total} 筆`
              : meta.file
                ? `檔案：${meta.file}（${formatBytes(meta.size)}）｜顯示 ${meta.total} 筆`
                : '準備就緒'}
        </span>
        <span className="font-mono-num">
          {meta.updatedAt ? `最後更新：${meta.updatedAt}` : ''}
        </span>
      </div>
    </div>
  );
}
