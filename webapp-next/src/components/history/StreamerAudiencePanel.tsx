import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Loader2, Search, UserSearch, X } from 'lucide-react';
import { api } from '../../api/client';
import { formatDuration, formatTimestamp } from '../../lib/format';
import type {
  StreamerAudienceMessageKind,
  StreamerAudienceSearchResponse,
} from '../../types/api';

interface StreamerAudiencePanelProps {
  roomId: number;
  streamerName: string;
}

function getKindBadge(
  kind: StreamerAudienceMessageKind,
  extra?: string,
  text?: string
): {
  label: string;
  bg: string;
  color: string;
} {
  switch (kind) {
    case 'sc':
      return { label: 'SC', bg: 'var(--warn-soft)', color: 'var(--warn)' };
    case 'guard': {
      const combined = `${extra ?? ''} ${text ?? ''}`;
      if (/Lv\.?\s*1\b/i.test(combined) || combined.includes('總督') || combined.includes('总督')) {
        return { label: '總督', bg: 'var(--warn-soft)', color: 'var(--warn)' };
      }
      if (/Lv\.?\s*2\b/i.test(combined) || combined.includes('提督')) {
        return { label: '提督', bg: 'var(--accent-soft)', color: 'var(--accent)' };
      }
      if (/Lv\.?\s*3\b/i.test(combined) || combined.includes('艦長') || combined.includes('舰长')) {
        return { label: '艦長', bg: 'var(--live-soft)', color: 'var(--live)' };
      }
      return { label: '上艦', bg: 'var(--live-soft)', color: 'var(--live)' };
    }
    case 'gift':
      return { label: '禮物', bg: 'var(--ok-soft)', color: 'var(--ok)' };
    default:
      return { label: '彈幕', bg: 'var(--bg-subtle)', color: 'var(--text-secondary)' };
  }
}

export function StreamerAudiencePanel({ roomId, streamerName }: StreamerAudiencePanelProps) {
  const [queryInput, setQueryInput] = useState('');
  const [selectedUid, setSelectedUid] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<StreamerAudienceSearchResponse | null>(null);

  const searchSeqRef = useRef(0);

  // Reset lookup state when navigating to a different streamer
  useEffect(() => {
    searchSeqRef.current += 1;
    setQueryInput('');
    setSelectedUid(null);
    setLoading(false);
    setError(null);
    setResult(null);
  }, [roomId]);

  const executeSearch = async (rawQuery: string) => {
    const q = rawQuery.trim();
    if (!q) return;

    const seq = ++searchSeqRef.current;
    setLoading(true);
    setError(null);
    setSelectedUid(null);
    try {
      const data = await api.searchStreamerAudience(roomId, {
        q,
        limit_per_session: 20,
      });
      if (seq !== searchSeqRef.current) return;
      setResult(data);
    } catch (err) {
      if (seq !== searchSeqRef.current) return;
      setError(err instanceof Error ? err.message : '觀眾互動反查失敗');
      setResult(null);
    } finally {
      if (seq === searchSeqRef.current) {
        setLoading(false);
      }
    }
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    void executeSearch(queryInput);
  };

  const handleClear = () => {
    searchSeqRef.current += 1;
    setLoading(false);
    setQueryInput('');
    setSelectedUid(null);
    setError(null);
    setResult(null);
  };

  const visibleSessions = useMemo(() => {
    if (!result) return [];
    if (!selectedUid) return result.sessions;
    return result.sessions
      .map((session) => {
        const filteredMsgs = session.messages.filter((m) => m.uid === selectedUid);
        return {
          ...session,
          messages: filteredMsgs,
          filteredCount: filteredMsgs.length,
        };
      })
      .filter((s) => s.messages.length > 0);
  }, [result, selectedUid]);

  return (
    <div className="space-y-4">
      {/* Search form */}
      <form onSubmit={handleSubmit} className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-0 w-full flex-1 sm:min-w-[240px] sm:max-w-md">
          <Search
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2"
            style={{ color: 'var(--text-muted)' }}
          />
          <input
            type="text"
            value={queryInput}
            onChange={(e) => setQueryInput(e.target.value)}
            placeholder="輸入觀眾暱稱或 UID，查詢在該主播的彈幕與互動紀錄..."
            aria-label="觀眾暱稱或 UID"
            className="h-9 w-full rounded-md border pr-8 pl-9 text-sm"
            style={{
              background: 'var(--bg-elevated)',
              borderColor: 'var(--border-strong)',
              color: 'var(--text-primary)',
            }}
          />
          {queryInput && (
            <button
              type="button"
              onClick={handleClear}
              aria-label="清除搜尋"
              className="absolute top-1/2 right-2 flex h-5 w-5 -translate-y-1/2 cursor-pointer items-center justify-center rounded hover:bg-[var(--bg-hover)]"
              style={{ color: 'var(--text-muted)' }}
            >
              <X aria-hidden="true" className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        <button
          type="submit"
          disabled={loading || !queryInput.trim()}
          className="inline-flex min-h-[40px] w-full items-center justify-center gap-1.5 rounded-md px-4 text-sm font-semibold transition-opacity disabled:opacity-50 sm:h-9 sm:min-h-0 sm:w-auto"
          style={{
            background: 'var(--primary-btn)',
            color: 'var(--primary-btn-text)',
          }}
        >
          {loading ? (
            <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin" />
          ) : (
            <UserSearch aria-hidden="true" className="h-4 w-4" />
          )}
          {loading ? '查詢中...' : '查詢'}
        </button>
      </form>

      {/* Error */}
      {error && (
        <div
          className="rounded-md border px-3.5 py-2.5 text-xs"
          style={{
            background: 'var(--danger-soft)',
            borderColor: 'var(--danger)',
            color: 'var(--danger)',
          }}
        >
          {error}
        </div>
      )}

      {/* Idle prompt */}
      {!loading && !error && !result && (
        <div
          className="rounded-lg border border-dashed px-4 py-8 text-center text-xs"
          style={{
            borderColor: 'var(--border-strong)',
            color: 'var(--text-muted)',
          }}
        >
          輸入觀眾暱稱（支援部分比對）或 UID 後按 Enter，即可即時掃描「{streamerName}」已錄製的彈幕檔（彈幕、SC、上艦、禮物）。
        </div>
      )}

      {/* Loading */}
      {loading && (
        <div
          className="flex items-center justify-center gap-2 rounded-lg border py-10 text-xs"
          style={{
            borderColor: 'var(--border-subtle)',
            color: 'var(--text-muted)',
          }}
        >
          <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin" />
          正在掃描歷史彈幕檔案，請稍候...
        </div>
      )}

      {/* Result */}
      {!loading && result && (
        <div className="space-y-4">
          {/* Result overview */}
          <div
            className="flex flex-wrap items-center justify-between gap-2 rounded-md border px-3.5 py-2.5 text-xs"
            style={{
              background: 'var(--bg-subtle)',
              borderColor: 'var(--border-subtle)',
            }}
          >
            <div style={{ color: 'var(--text-secondary)' }}>
              關鍵字：<strong style={{ color: 'var(--text-primary)' }}>「{result.query}」</strong>
            </div>
            <div className="font-mono-num flex flex-wrap items-center gap-3" style={{ color: 'var(--text-secondary)' }}>
              <span>已掃描 {result.scanned_session_count} 場</span>
              <span>
                命中 <strong style={{ color: 'var(--text-primary)' }}>{result.matched_session_count}</strong> 場
              </span>
              <span>
                累計 <strong style={{ color: 'var(--text-primary)' }}>{result.total_messages.toLocaleString()}</strong> 條互動
              </span>
            </div>
          </div>

          {result.total_messages === 0 && result.matched_users.length === 0 ? (
            <div
              className="rounded-lg border py-10 text-center text-sm"
              style={{
                borderColor: 'var(--border-subtle)',
                color: 'var(--text-muted)',
              }}
            >
              已掃描 {result.scanned_session_count} 場錄播，找不到符合「{result.query}」的互動紀錄。
            </div>
          ) : (
            <>
              {/* Matched audience summary chips */}
              {result.matched_users.length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
                    符合觀眾（{result.matched_users.length} 位{result.matched_users.length > 1 ? '，點擊可篩選特定觀眾' : ''}）
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {result.matched_users.length > 1 && (
                      <button
                        type="button"
                        onClick={() => setSelectedUid(null)}
                        className="max-w-full rounded-full border px-2.5 py-1 text-left text-xs font-medium transition-colors"
                        style={{
                          background: selectedUid === null ? 'var(--primary-btn)' : 'var(--bg-subtle)',
                          color: selectedUid === null ? 'var(--primary-btn-text)' : 'var(--text-secondary)',
                          borderColor: selectedUid === null ? 'var(--primary-btn)' : 'var(--border-strong)',
                        }}
                      >
                        全部 ({result.matched_users.length})
                      </button>
                    )}

                    {result.matched_users.map((u) => {
                      const active = selectedUid === u.uid;
                      return (
                        <button
                          key={`${u.uid}-${u.user}`}
                          type="button"
                          onClick={() => setSelectedUid(active ? null : u.uid)}
                          className="inline-flex max-w-full flex-wrap items-center gap-1.5 rounded-full border px-2.5 py-1 text-left text-xs transition-colors hover:bg-[var(--bg-hover)]"
                          style={{
                            background: active ? 'var(--primary-btn)' : 'var(--bg-surface)',
                            color: active ? 'var(--primary-btn-text)' : 'var(--text-primary)',
                            borderColor: active ? 'var(--primary-btn)' : 'var(--border-strong)',
                          }}
                        >
                          <span className="break-words font-semibold">{u.user || '未知觀眾'}</span>
                          {u.uid && (
                            <span
                              className="font-mono-num text-[11px] opacity-75"
                            >
                              UID {u.uid}
                            </span>
                          )}
                          <span className="font-mono-num text-[11px] opacity-80">
                            · {u.total_messages} 條 / {u.session_count} 場
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Grouped session cards */}
              <div className="space-y-3">
                {visibleSessions.map((session) => (
                  <article
                    key={session.session_id}
                    className="overflow-hidden rounded-lg border"
                    style={{
                      background: 'var(--bg-surface)',
                      borderColor: 'var(--border-subtle)',
                    }}
                  >
                    <div
                      className="flex flex-wrap items-center justify-between gap-2 border-b px-3.5 py-2.5"
                      style={{
                        background: 'var(--bg-subtle)',
                        borderColor: 'var(--border-subtle)',
                      }}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <div
                            className="truncate text-sm font-semibold"
                            style={{ color: 'var(--text-primary)' }}
                            title={session.title}
                          >
                            {session.title || '（無標題）'}
                          </div>
                          {session.status === 'offline_revenue' && (
                            <span
                              className="shrink-0 rounded px-1.5 py-0.5 text-[11px] font-semibold"
                              style={{ background: 'var(--info-soft)', color: 'var(--info)' }}
                            >
                              離線流水
                            </span>
                          )}
                        </div>
                        <div
                          className="font-mono-num mt-0.5 flex flex-wrap items-center gap-x-3 text-xs"
                          style={{ color: 'var(--text-muted)' }}
                        >
                          <span>{formatTimestamp(session.started_at)}</span>
                          {session.status !== 'offline_revenue' && (
                            <span>時長 {formatDuration(session.duration_sec)}</span>
                          )}
                        </div>
                      </div>

                      <div className="font-mono-num shrink-0 text-right text-xs">
                        <span
                          className="rounded px-2 py-0.5 font-semibold"
                          style={{
                            background: 'var(--bg-surface)',
                            color: 'var(--text-primary)',
                            border: '1px solid var(--border-subtle)',
                          }}
                        >
                          {selectedUid
                            ? `${session.messages.length} 條顯示`
                            : `${session.message_count} 條互動`}
                        </span>
                        {!selectedUid && session.message_count > session.messages.length && (
                          <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                            顯示前 {session.messages.length} 條
                          </div>
                        )}
                      </div>
                    </div>

                    <ul className="m-0 divide-y p-0 list-none" style={{ borderColor: 'var(--border-subtle)' }}>
                      {session.messages.map((msg, idx) => {
                        const badge = getKindBadge(msg.kind, msg.extra, msg.text);
                        const isOfflineSession = session.status === 'offline_revenue';
                        return (
                          <li
                            key={`${session.session_id}-${idx}-${msg.time_sec}`}
                            className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1 px-3.5 py-2 text-xs"
                            style={{ borderColor: 'var(--border-subtle)' }}
                          >
                            <span
                              className={
                                isOfflineSession
                                  ? 'font-mono-num shrink-0'
                                  : 'font-mono-num w-16 shrink-0'
                              }
                              style={{ color: 'var(--text-muted)' }}
                              title={isOfflineSession ? '事件發生時間' : '相對於開播的時間點'}
                            >
                              {isOfflineSession
                                ? formatTimestamp(msg.time_sec)
                                : formatDuration(msg.time_sec)}
                            </span>

                            <span
                              className="shrink-0 rounded px-1.5 py-0.5 text-[11px] font-semibold"
                              style={{ background: badge.bg, color: badge.color }}
                            >
                              {badge.label}
                            </span>

                            <span className="min-w-0 break-words font-semibold" style={{ color: 'var(--text-primary)' }}>
                              {msg.user || '匿名'}
                              {msg.uid && (
                                <span
                                  className="font-mono-num ml-1 font-normal"
                                  style={{ color: 'var(--text-muted)' }}
                                >
                                  ({msg.uid})
                                </span>
                              )}
                            </span>

                            <span
                              className="min-w-0 flex-1 basis-full break-words sm:basis-auto"
                              style={{ color: 'var(--text-primary)' }}
                            >
                              {msg.text || (msg.extra ? '' : '（無文字內容）')}
                            </span>

                            {msg.extra && (
                              <span
                                className="font-mono-num max-w-full break-words rounded px-1.5 py-0.5 text-[11px] sm:shrink-0"
                                style={{
                                  background: 'var(--bg-subtle)',
                                  color: 'var(--text-secondary)',
                                }}
                              >
                                {msg.extra}
                              </span>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  </article>
                ))}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
