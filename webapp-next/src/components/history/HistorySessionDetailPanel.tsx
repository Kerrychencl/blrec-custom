import { AlertTriangle, ArrowLeft, FileVideo, Layers, RotateCcw } from 'lucide-react';
import { RateTrendChart } from '../RateTrendChart';
import {
  basename,
  formatBytes,
  formatDuration,
  formatQualityLabel,
  formatStreamFormat,
  formatTimestamp,
} from '../../lib/format';
import type {
  HistoryMetricsResponse,
  HistorySessionDetail,
  ManualRemuxJob,
  PostprocessFailedItem,
} from '../../types/api';
import {
  formatRmb,
  getActiveGuardTiers,
  getGuardMultiMonthBadge,
  getPostprocessBadge,
  normalizePathKey,
  RANGE_OPTIONS,
} from './historyHelpers';
import { GuardRevenueItems } from './GuardRevenueItems';
import { RemuxFileButton } from './RemuxFileButton';

interface HistorySessionDetailPanelProps {
  isSingleSessionMode: boolean;
  currentRoomLabel: string;
  rangeHours: number;
  onRangeHoursChange: (hours: number) => void;
  onBackToOverview: () => void;
  sessionDetail: HistorySessionDetail | null;
  detailLoading: boolean;
  metricsData: HistoryMetricsResponse | null;
  metricsLoading: boolean;
  isDetailInterrupted: boolean;
  failedByFileKey: Map<string, PostprocessFailedItem>;
  retryingKeys: Set<string>;
  onRetryFile: (matched: PostprocessFailedItem) => void;
  remuxActiveJobsByPath?: Map<string, ManualRemuxJob>;
  remuxSubmittingPaths?: Set<string>;
  onRemuxFile?: (sourcePath: string) => void;
  onMergeSessionFiles?: (paths: string[]) => void;
}

export function HistorySessionDetailPanel({
  isSingleSessionMode,
  currentRoomLabel,
  rangeHours,
  onRangeHoursChange,
  onBackToOverview,
  sessionDetail,
  detailLoading,
  metricsData,
  metricsLoading,
  isDetailInterrupted,
  failedByFileKey,
  retryingKeys,
  onRetryFile,
  remuxActiveJobsByPath,
  remuxSubmittingPaths,
  onRemuxFile,
  onMergeSessionFiles,
}: HistorySessionDetailPanelProps) {
  return (
    <section
      aria-label="速率趨勢曲線"
      className="rounded-lg border p-4"
      style={{
        background: 'var(--bg-surface)',
        borderColor: 'var(--border-subtle)',
        boxShadow: 'var(--shadow-card)',
      }}
    >
      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
        <div className="min-w-0 sm:flex-1">
          {isSingleSessionMode ? (
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold" style={{ color: 'var(--text-primary)' }}>
                單場速率趨勢
              </h2>
              {sessionDetail && (
                <>
                  <span
                    className="font-mono-num rounded px-2 py-0.5 text-xs font-medium"
                    style={{
                      background: 'var(--bg-subtle)',
                      color: 'var(--text-secondary)',
                    }}
                  >
                    #{sessionDetail.room_id}
                  </span>
                  <span className="text-sm font-medium" style={{ color: 'var(--text-primary)' }}>
                    {sessionDetail.user_name || '未知主播'}
                  </span>
                  <span
                    className="max-w-full min-w-0 line-clamp-2 text-sm sm:truncate"
                    style={{ color: 'var(--text-secondary)' }}
                    title={sessionDetail.title}
                  >
                    {sessionDetail.title || '（無標題）'}
                  </span>
                </>
              )}
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold" style={{ color: 'var(--text-primary)' }}>
                速率趨勢曲線
              </h2>
              <span
                className="rounded px-2 py-0.5 text-xs"
                style={{
                  background: 'var(--bg-subtle)',
                  color: 'var(--text-secondary)',
                }}
              >
                {currentRoomLabel}
              </span>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {isSingleSessionMode ? (
            <button
              type="button"
              onClick={onBackToOverview}
              className="flex h-8 cursor-pointer items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
              style={{
                borderColor: 'var(--border-strong)',
                color: 'var(--text-primary)',
              }}
            >
              <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" />
              返回區間總覽
            </button>
          ) : (
            <div
              role="group"
              aria-label="時間區間"
              className="flex flex-wrap items-center gap-1 rounded-md border p-0.5"
              style={{
                borderColor: 'var(--border-subtle)',
                background: 'var(--bg-canvas)',
              }}
            >
              {RANGE_OPTIONS.map((opt) => {
                const active = rangeHours === opt.hours;
                return (
                  <button
                    key={opt.hours}
                    type="button"
                    onClick={() => onRangeHoursChange(opt.hours)}
                    className="h-7 cursor-pointer rounded px-2.5 text-xs font-medium transition-colors"
                    style={{
                      background: active ? 'var(--bg-hover)' : 'transparent',
                      color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                    }}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>

      <RateTrendChart
        points={isSingleSessionMode ? (sessionDetail?.metrics ?? []) : (metricsData?.points ?? [])}
        loading={isSingleSessionMode ? detailLoading : metricsLoading}
        startTs={isSingleSessionMode ? sessionDetail?.started_at : metricsData?.start_ts}
        endTs={
          isSingleSessionMode
            ? (sessionDetail?.ended_at ?? sessionDetail?.last_heartbeat_at)
            : metricsData?.end_ts
        }
        interruptedAt={isDetailInterrupted ? sessionDetail?.last_heartbeat_at : null}
        emptyText={
          isSingleSessionMode
            ? '此場次無速率取樣資料。'
            : '此時間區間尚無速率取樣資料。'
        }
      />

      {/* Single-Session Detail Panel */}
      {isSingleSessionMode && sessionDetail && (
        <div
          className="mt-4 space-y-3 border-t pt-4"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          {isDetailInterrupted && (
            <div
              className="flex flex-wrap items-start gap-2.5 rounded-md border px-3 py-2.5 text-xs"
              style={{
                background: 'var(--danger-soft)',
                borderColor: 'var(--danger)',
                color: 'var(--danger)',
              }}
            >
              <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="font-semibold">
                  異常中斷原因：{sessionDetail.interrupted_reason || '未記錄明確中斷原因'}
                </div>
                <div className="font-mono-num">
                  最後存活時間：{formatTimestamp(sessionDetail.last_heartbeat_at)}
                </div>
              </div>
            </div>
          )}

          {!isDetailInterrupted && sessionDetail.health_summary && (
            <div
              className="flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-xs"
              style={{
                background:
                  sessionDetail.health_status === 'error'
                    ? 'var(--danger-soft)'
                    : 'var(--warn-soft)',
                borderColor:
                  sessionDetail.health_status === 'error'
                    ? 'var(--danger)'
                    : 'var(--warn)',
                color:
                  sessionDetail.health_status === 'error'
                    ? 'var(--danger)'
                    : 'var(--warn)',
              }}
            >
              <AlertTriangle aria-hidden="true" className="h-4 w-4 shrink-0" />
              <span className="font-semibold">過程體檢提醒：</span>
              <span>{sessionDetail.health_summary}</span>
            </div>
          )}

          <div
            className="grid grid-cols-1 gap-1.5 text-xs sm:flex sm:flex-wrap sm:gap-x-5"
            style={{ color: 'var(--text-secondary)' }}
          >
            <span>
              開始時間：
              <strong className="font-mono-num" style={{ color: 'var(--text-primary)' }}>
                {formatTimestamp(sessionDetail.started_at)}
              </strong>
            </span>
            <span>
              {isDetailInterrupted ? '最後存活：' : '結束時間：'}
              <strong className="font-mono-num" style={{ color: 'var(--text-primary)' }}>
                {formatTimestamp(sessionDetail.ended_at ?? sessionDetail.last_heartbeat_at)}
              </strong>
            </span>
            <span>
              錄製時長：
              <strong className="font-mono-num" style={{ color: 'var(--text-primary)' }}>
                {formatDuration(sessionDetail.duration_sec)}
              </strong>
            </span>
            <span>
              總大小：
              <strong className="font-mono-num" style={{ color: 'var(--text-primary)' }}>
                {sessionDetail.status === 'danmaku_only' ? '—' : formatBytes(sessionDetail.total_size)}
              </strong>
            </span>
            {sessionDetail.area_name && (
              <span>
                分區：
                <strong style={{ color: 'var(--text-primary)' }}>
                  {sessionDetail.area_name}
                </strong>
              </span>
            )}
            {(sessionDetail.quality_number || sessionDetail.stream_format) && (
              <span className="inline-flex items-center gap-1">
                畫質：
                {sessionDetail.quality_number && (
                  <strong
                    className={
                      sessionDetail.is_transcoded ? 'rounded px-1.5 py-0.5' : undefined
                    }
                    style={
                      sessionDetail.is_transcoded
                        ? { background: 'var(--warn-soft)', color: 'var(--warn)' }
                        : { color: 'var(--text-primary)' }
                    }
                    title={sessionDetail.is_transcoded ? 'Bilibili 二壓轉碼串流' : undefined}
                  >
                    {formatQualityLabel(sessionDetail.quality_number, sessionDetail.is_transcoded)}
                  </strong>
                )}
                {sessionDetail.stream_format && (
                  <span className="font-mono-num" style={{ color: 'var(--text-muted)' }}>
                    ({formatStreamFormat(sessionDetail.stream_format)})
                  </span>
                )}
              </span>
            )}
            {sessionDetail.was_resumed_from_skip && (
              <span
                className="rounded px-1.5 py-0.5 text-[11px] font-medium"
                style={{ background: 'var(--info-soft)', color: 'var(--info)' }}
                title="本場曾設定跳過錄製，後續已恢復錄製"
              >
                曾跳過後恢復
              </span>
            )}
          </div>

          {/* Estimated Session Revenue Card */}
          <div
            className="rounded-md border px-3 py-2.5 text-xs"
            style={{
              borderColor: 'var(--border-subtle)',
              background: 'var(--bg-canvas)',
            }}
          >
            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1.5">
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="font-semibold" style={{ color: 'var(--text-secondary)' }}>
                  本場預估總流水
                </span>
                <span
                  className="font-mono-num text-base font-bold"
                  style={{
                    color:
                      sessionDetail.total_revenue_yuan != null &&
                      sessionDetail.total_revenue_yuan > 0
                        ? 'var(--text-primary)'
                        : 'var(--text-muted)',
                  }}
                >
                  {formatRmb(sessionDetail.total_revenue_yuan)}
                </span>
              </div>

              {sessionDetail.total_revenue_yuan != null &&
                (() => {
                  const activeGuardTiers = getActiveGuardTiers(sessionDetail);
                  const guardMultiMonth = getGuardMultiMonthBadge(sessionDetail);
                  return (
                    <div
                      className="font-mono-num flex flex-wrap items-center gap-x-3 gap-y-1 text-xs"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      <GuardRevenueItems
                        tiers={activeGuardTiers}
                        multiMonth={guardMultiMonth}
                        guardRevenue={sessionDetail.guard_revenue_yuan}
                        boldAmount
                      />
                      <span>
                        SC{' '}
                        <strong style={{ color: 'var(--text-primary)' }}>
                          {formatRmb(sessionDetail.sc_revenue_yuan ?? 0)}
                        </strong>
                      </span>
                      <span>
                        禮物{' '}
                        <strong style={{ color: 'var(--text-primary)' }}>
                          {formatRmb(sessionDetail.gift_revenue_yuan ?? 0)}
                        </strong>
                      </span>
                    </div>
                  );
                })()}
            </div>
            <div className="mt-1.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
              依實際送出禮物與盲盒爆出價值計算，不含未送出紅包；上艦優先採實付價
            </div>
          </div>

          {(sessionDetail.title_history?.length ?? 0) > 1 && (
            <div
              className="rounded-md border px-3 py-2.5 text-xs"
              style={{
                borderColor: 'var(--border-subtle)',
                background: 'var(--bg-canvas)',
              }}
            >
              <div className="mb-1.5 font-semibold" style={{ color: 'var(--text-secondary)' }}>
                中途改標題紀錄（共 {sessionDetail.title_history!.length - 1} 次變更）
              </div>
              <ul className="space-y-1">
                {sessionDetail.title_history!.map((entry, idx) => {
                  const offsetSec = Math.max(0, entry.ts - sessionDetail.started_at);
                  return (
                    <li key={`${entry.ts}-${idx}`} className="flex flex-wrap items-baseline gap-2">
                      <span className="font-mono-num shrink-0" style={{ color: 'var(--accent)' }}>
                        {idx === 0 ? '開播原標題' : `+${formatDuration(offsetSec)}`}
                      </span>
                      <span className="font-mono-num shrink-0" style={{ color: 'var(--text-muted)' }}>
                        ({formatTimestamp(entry.ts)})
                      </span>
                      <span className="min-w-0 break-words" style={{ color: 'var(--text-primary)' }}>{entry.title}</span>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}

          {/* Session Files List */}
          <div>
            <div
              className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs font-semibold"
              style={{ color: 'var(--text-secondary)' }}
            >
              <span className="inline-flex items-center gap-1.5">
                <FileVideo aria-hidden="true" className="h-3.5 w-3.5" />
                <span>錄製檔案明細（{sessionDetail.files.length}）</span>
              </span>
              {sessionDetail.status !== 'danmaku_only' &&
                sessionDetail.files.length >= 2 &&
                onMergeSessionFiles && (
                <button
                  type="button"
                  onClick={() =>
                    onMergeSessionFiles(
                      sessionDetail.files
                        .map((f) => f.result_path || f.source_path)
                        .filter((p): p is string => Boolean(p))
                    )
                  }
                  className="inline-flex h-6 cursor-pointer items-center gap-1 rounded border px-2 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
                  style={{
                    borderColor: 'var(--border-strong)',
                    background: 'var(--bg-surface)',
                    color: 'var(--text-primary)',
                  }}
                >
                  <Layers aria-hidden="true" className="h-3 w-3" style={{ color: 'var(--accent)' }} />
                  合併本場分段
                </button>
              )}
            </div>

            {sessionDetail.files.length === 0 ? (
              <div
                className="rounded-md border px-3 py-3 text-xs"
                style={{
                  borderColor: 'var(--border-subtle)',
                  background: 'var(--bg-canvas)',
                  color: 'var(--text-muted)',
                }}
              >
                {sessionDetail.status === 'danmaku_only'
                  ? '本場已跳過錄影，僅保留內部彈幕封存與互動統計。'
                  : '此場次尚未記錄任何錄製檔案。'}
              </div>
            ) : (
              <div
                className="divide-y rounded-md border"
                style={{
                  borderColor: 'var(--border-subtle)',
                  background: 'var(--bg-canvas)',
                }}
              >
                {sessionDetail.files.map((file) => {
                  const pp = getPostprocessBadge(file.postprocess_status);
                  const displayPath = file.result_path || file.source_path;
                  const matchedFailed =
                    file.postprocess_status === 'failed'
                      ? failedByFileKey.get(`${file.room_id}:${normalizePathKey(file.source_path)}`)
                      : undefined;
                  const isFileRetrying =
                    matchedFailed != null && retryingKeys.has(`file:${matchedFailed.id}`);
                  return (
                    <div
                      key={file.id}
                      className="flex flex-col gap-1 px-3 py-2 text-xs sm:flex-row sm:items-center sm:justify-between"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <div className="min-w-0 flex-1">
                        <div
                          className="font-mono-num truncate font-medium"
                          style={{ color: 'var(--text-primary)' }}
                          title={displayPath}
                        >
                          {basename(displayPath)}
                        </div>
                        {file.postprocess_error && (
                          <div
                            className="mt-0.5 break-words text-xs"
                            style={{ color: 'var(--danger)' }}
                          >
                            錯誤：{file.postprocess_error}
                          </div>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 sm:shrink-0">
                        <span
                          className="font-mono-num"
                          style={{ color: 'var(--text-secondary)' }}
                        >
                          {formatBytes(file.file_size)}
                        </span>
                        <span
                          className="rounded px-2 py-0.5 text-xs font-medium"
                          style={{ background: pp.bg, color: pp.color }}
                        >
                          {pp.label}
                        </span>
                        {matchedFailed && (
                          <button
                            type="button"
                            disabled={isFileRetrying}
                            onClick={() => void onRetryFile(matchedFailed)}
                            className="inline-flex h-6 min-h-[36px] cursor-pointer items-center gap-1 rounded border px-2 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-0"
                            style={{
                              borderColor: 'var(--border-strong)',
                              color: 'var(--text-primary)',
                            }}
                          >
                            <RotateCcw
                              aria-hidden="true"
                              className={`h-3 w-3 ${isFileRetrying ? 'animate-spin' : ''}`}
                            />
                            {isFileRetrying ? '重試中...' : '重新轉檔'}
                          </button>
                        )}
                        {sessionDetail.status !== 'danmaku_only' && (
                          <RemuxFileButton
                            displayPath={displayPath}
                            postprocessStatus={file.postprocess_status}
                            sessionStatus={sessionDetail.status}
                            hasFailedRetry={Boolean(matchedFailed)}
                            activeJobsByPath={remuxActiveJobsByPath}
                            submittingPaths={remuxSubmittingPaths}
                            onRemux={onRemuxFile}
                          />
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
