import { FileVideo, MessageSquareText } from 'lucide-react';
import { basename, formatBytes, formatFileStatus } from '../../lib/format';
import type { DanmakuFileDetail, VideoFileDetail } from '../../types/api';

interface RecordedFilesSectionProps {
  videos: VideoFileDetail[];
  danmakus: DanmakuFileDetail[];
}

export function RecordedFilesSection({ videos, danmakus }: RecordedFilesSectionProps) {
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <section className="space-y-2">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold">
          <FileVideo aria-hidden="true" className="h-4 w-4" style={{ color: 'var(--accent)' }} />
          已錄製影片清單 ({videos.length})
        </h2>
        <div tabIndex={0} role="region" aria-label="已錄製影片清單" className="table-wrapper scroller max-h-96">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">檔名</th>
                <th scope="col">大小</th>
                <th scope="col">狀態</th>
              </tr>
            </thead>
            <tbody>
              {videos.length === 0 ? (
                <tr>
                  <td colSpan={3} className="py-6 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
                    目前尚無本次工作階段的影片紀錄
                  </td>
                </tr>
              ) : (
                videos.map((v) => (
                  <tr key={v.path}>
                    <td className="font-mono-num max-w-[22rem] truncate text-xs" title={v.path}>
                      {basename(v.path)}
                    </td>
                    <td className="font-mono-num whitespace-nowrap text-xs">
                      {formatBytes(v.size)}
                    </td>
                    <td className="whitespace-nowrap text-xs">
                      <span
                        className="rounded-full px-2 py-0.5 text-xs font-medium"
                        style={{
                          background:
                            v.status === 'completed'
                              ? 'var(--ok-soft)'
                              : v.status === 'recording'
                                ? 'var(--live-soft)'
                                : 'var(--warn-soft)',
                          color:
                            v.status === 'completed'
                              ? 'var(--ok)'
                              : v.status === 'recording'
                                ? 'var(--live)'
                                : 'var(--warn)',
                        }}
                      >
                        {formatFileStatus(v.status)}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="space-y-2">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold">
          <MessageSquareText aria-hidden="true" className="h-4 w-4" style={{ color: 'var(--accent)' }} />
          已錄製彈幕檔清單 ({danmakus.length})
        </h2>
        <div tabIndex={0} role="region" aria-label="已錄製彈幕檔清單" className="table-wrapper scroller max-h-96">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">檔名</th>
                <th scope="col">大小</th>
                <th scope="col">狀態</th>
              </tr>
            </thead>
            <tbody>
              {danmakus.length === 0 ? (
                <tr>
                  <td colSpan={3} className="py-6 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
                    目前尚無本次工作階段的彈幕檔紀錄
                  </td>
                </tr>
              ) : (
                danmakus.map((d) => (
                  <tr key={d.path}>
                    <td className="font-mono-num max-w-[22rem] truncate text-xs" title={d.path}>
                      {basename(d.path)}
                    </td>
                    <td className="font-mono-num whitespace-nowrap text-xs">
                      {formatBytes(d.size)}
                    </td>
                    <td className="whitespace-nowrap text-xs">
                      <span
                        className="rounded-full px-2 py-0.5 text-xs font-medium"
                        style={{
                          background: d.status === 'completed' ? 'var(--ok-soft)' : 'var(--live-soft)',
                          color: d.status === 'completed' ? 'var(--ok)' : 'var(--live)',
                        }}
                      >
                        {formatFileStatus(d.status)}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
