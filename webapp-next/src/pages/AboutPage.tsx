import { useEffect, useState } from 'react';
import { ExternalLink } from 'lucide-react';
import { api } from '../api/client';
import { useLiveMonitor } from '../context/LiveMonitorContext';
import { formatPercent, formatTimestamp } from '../lib/format';
import type { AppInfo } from '../types/api';

const PROJECT_LINKS: ReadonlyArray<{ label: string; text: string; href: string }> = [
  {
    label: '專案主頁',
    text: 'https://github.com/Kerrychencl/blrec-custom',
    href: 'https://github.com/Kerrychencl/blrec-custom',
  },
  {
    label: '授權條款',
    text: 'GNU GPLv3',
    href: 'https://choosealicense.com/licenses/gpl-3.0',
  },
];

export function AboutPage() {
  const { appStatus } = useLiveMonitor();
  const [info, setInfo] = useState<AppInfo | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    api
      .getAppInfo()
      .then((data) => {
        if (!cancelled) setInfo(data);
      })
      .catch(() => {
        // ignore transient or auth errors cleanly
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <div>
        <h1 className="text-lg font-bold tracking-tight">關於 blrec</h1>
        <p className="mt-0.5 text-xs" style={{ color: 'var(--text-muted)' }}>
          本機自訂版專案資訊與程式執行狀態
        </p>
      </div>

      {/* Original Legacy About Info List */}
      <section
        className="rounded-lg border"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <div
          className="border-b px-4 py-3 text-sm font-semibold"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          專案資訊
        </div>
        <dl className="m-0 text-sm">
          <div className="grid grid-cols-1 gap-1 px-4 py-3 sm:grid-cols-[8rem_1fr]">
            <dt className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
              目前版本
            </dt>
            <dd className="font-mono-num m-0 font-semibold">
              {info ? `${info.name} ${info.version}` : loading ? '載入中...' : '—'}
            </dd>
          </div>
          {PROJECT_LINKS.map((item) => (
            <div
              key={item.label}
              className="grid grid-cols-1 gap-1 border-t px-4 py-3 sm:grid-cols-[8rem_1fr]"
              style={{ borderColor: 'var(--border-subtle)' }}
            >
              <dt className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
                {item.label}
              </dt>
              <dd className="m-0">
                <a
                  href={item.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 break-all py-1 text-sm no-underline hover:underline"
                  style={{ color: 'var(--text-primary)' }}
                >
                  <span>{item.text}</span>
                  <ExternalLink
                    aria-hidden="true"
                    className="h-3.5 w-3.5 shrink-0"
                    style={{ color: 'var(--text-muted)' }}
                  />
                </a>
              </dd>
            </div>
          ))}
        </dl>
      </section>

      {/* Live Resource Metrics */}
      <section aria-label="即時資源狀態" className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 sm:gap-3">
        {[
          { label: 'CPU 使用率', value: appStatus ? formatPercent(appStatus.cpu_percent) : '—' },
          { label: '記憶體使用率', value: appStatus ? formatPercent(appStatus.memory_percent) : '—' },
          { label: '執行緒數量', value: appStatus ? String(appStatus.num_threads) : '—' },
        ].map((item, idx) => (
          <div
            key={item.label}
            className={`rounded-lg border p-4 ${idx === 2 ? 'col-span-2 sm:col-span-1' : ''}`}
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
              {item.label}
            </div>
            <div className="font-mono-num mt-1 text-xl font-bold">{item.value}</div>
          </div>
        ))}
      </section>

      {/* Process Execution Info */}
      {info && (
        <section
          className="rounded-lg border p-4"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <h2 className="mb-3 text-sm font-semibold">程序執行資訊</h2>
          <dl className="grid gap-3 text-xs sm:grid-cols-2">
            {[
              ['程序編號 (PID)', String(info.pid)],
              ['父程序編號 (PPID)', String(info.ppid)],
              ['啟動時間', formatTimestamp(info.create_time)],
              ['工作目錄 (CWD)', info.cwd],
            ].map(([label, val]) => (
              <div
                key={label}
                className="rounded border px-3 py-2"
                style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-subtle)' }}
              >
                <dt style={{ color: 'var(--text-muted)' }}>{label}</dt>
                <dd className="font-mono-num m-0 mt-0.5 break-all font-medium">{val}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
    </div>
  );
}
