import { ShieldCheck } from 'lucide-react';
import { DELETE_STRATEGY_OPTIONS } from '../../lib/constants';
import type { Settings } from '../../types/api';
import {
  getOverrideInputStyle,
  OverrideControl,
  SwitchRow,
  type TaskTabHelpers,
} from './TaskOutputAndRecorderTabs';

export function TaskDanmakuTab({
  draft,
  globalSettings,
  setField,
  enableCustom,
  isInherited,
}: TaskTabHelpers) {
  return (
    <fieldset className="space-y-2.5 rounded-lg border p-3 sm:p-4" style={{ borderColor: 'var(--border-subtle)' }}>
      <legend className="px-1.5 text-sm font-semibold">彈幕錄製覆寫</legend>
      <div className="flex flex-col gap-2">
        {(
          [
            ['recordGiftSend', '記錄禮物'],
            ['recordFreeGifts', '記錄免費禮物'],
            ['recordGuardBuy', '記錄上艦'],
            ['recordSuperChat', '記錄醒目留言 (Super Chat)'],
            ['danmuUname', '彈幕前顯示使用者名稱'],
            ['saveRawDanmaku', '儲存原始彈幕 (JSON Lines)'],
          ] as const
        ).map(([key, label]) => (
          <SwitchRow
            key={key}
            label={label}
            checked={draft.danmaku[key] ?? globalSettings.danmaku[key]}
            inherited={isInherited('danmaku', key)}
            onEnableCustom={() => enableCustom('danmaku', key)}
            onResetGlobal={() => setField('danmaku', key, null)}
            onToggle={(next) => setField('danmaku', key, next)}
          />
        ))}
      </div>
    </fieldset>
  );
}

export function TaskPostprocessTab({
  draft,
  globalSettings,
  setField,
  enableCustom,
  isInherited,
}: TaskTabHelpers) {
  return (
    <fieldset className="space-y-3 rounded-lg border p-3 sm:p-4" style={{ borderColor: 'var(--border-subtle)' }}>
      <legend className="px-1.5 text-sm font-semibold">檔案後處理覆寫</legend>
      <div className="space-y-2.5">
        <div className="flex flex-col gap-2">
          <SwitchRow
            label="自動轉封裝為 MP4"
            checked={draft.postprocessing.remuxToMp4 ?? globalSettings.postprocessing.remuxToMp4}
            inherited={isInherited('postprocessing', 'remuxToMp4')}
            onEnableCustom={() => enableCustom('postprocessing', 'remuxToMp4')}
            onResetGlobal={() => setField('postprocessing', 'remuxToMp4', null)}
            onToggle={(next) => setField('postprocessing', 'remuxToMp4', next)}
          />
          <SwitchRow
            label="寫入額外中繼資料"
            checked={
              draft.postprocessing.injectExtraMetadata ??
              globalSettings.postprocessing.injectExtraMetadata
            }
            inherited={isInherited('postprocessing', 'injectExtraMetadata')}
            onEnableCustom={() => enableCustom('postprocessing', 'injectExtraMetadata')}
            onResetGlobal={() => setField('postprocessing', 'injectExtraMetadata', null)}
            onToggle={(next) => setField('postprocessing', 'injectExtraMetadata', next)}
          />
        </div>

        <div>
          <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 gap-y-1">
            <label htmlFor="task-delete-src" className="text-xs font-medium">
              刪除來源檔策略
            </label>
            <OverrideControl
              inherited={isInherited('postprocessing', 'deleteSource')}
              onEnableCustom={() => enableCustom('postprocessing', 'deleteSource')}
              onResetGlobal={() => setField('postprocessing', 'deleteSource', null)}
            />
          </div>
          <select
            id="task-delete-src"
            disabled={isInherited('postprocessing', 'deleteSource')}
            value={draft.postprocessing.deleteSource ?? globalSettings.postprocessing.deleteSource}
            onChange={(e) =>
              setField(
                'postprocessing',
                'deleteSource',
                e.target.value as Settings['postprocessing']['deleteSource']
              )
            }
            className="w-full rounded-md border px-2.5 py-1.5 text-sm"
            style={getOverrideInputStyle(isInherited('postprocessing', 'deleteSource'))}
          >
            {DELETE_STRATEGY_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>
      </div>
    </fieldset>
  );
}

interface TaskHeaderTabProps extends TaskTabHelpers {
  testingCookie: boolean;
  onTestCookie: () => void;
}

export function TaskHeaderTab({
  draft,
  globalSettings,
  setField,
  enableCustom,
  isInherited,
  testingCookie,
  onTestCookie,
}: TaskHeaderTabProps) {
  return (
    <fieldset className="space-y-3 rounded-lg border p-3 sm:p-4" style={{ borderColor: 'var(--border-subtle)' }}>
      <legend className="px-1.5 text-sm font-semibold">網路請求與 Cookie 覆寫</legend>
      <p className="text-xs" style={{ color: 'var(--warn)' }}>
        修改此區設定將重新連線該房間的彈幕接收器，若正在錄製可能短暫漏收數秒彈幕。
      </p>

      <div>
        <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 gap-y-1">
          <label htmlFor="task-ua" className="text-xs font-medium">
            User-Agent
          </label>
          <OverrideControl
            inherited={isInherited('header', 'userAgent')}
            onEnableCustom={() => enableCustom('header', 'userAgent')}
            onResetGlobal={() => setField('header', 'userAgent', null)}
          />
        </div>
        <input
          id="task-ua"
          type="text"
          disabled={isInherited('header', 'userAgent')}
          value={draft.header.userAgent ?? globalSettings.header.userAgent}
          onChange={(e) => setField('header', 'userAgent', e.target.value)}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className="font-mono-num w-full break-all rounded-md border px-3 py-1.5 text-xs"
          style={getOverrideInputStyle(isInherited('header', 'userAgent'))}
        />
      </div>

      <div>
        <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 gap-y-1">
          <label htmlFor="task-cookie" className="text-xs font-medium">
            Cookie
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={testingCookie}
              onClick={onTestCookie}
              className="inline-flex min-h-8 items-center gap-1 rounded border px-2.5 py-1 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:min-h-0 sm:px-2 sm:py-0.5"
              style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
            >
              <ShieldCheck aria-hidden="true" className="h-3.5 w-3.5" />
              {testingCookie ? '驗證中...' : '驗證 Cookie'}
            </button>
            <OverrideControl
              inherited={isInherited('header', 'cookie')}
              onEnableCustom={() => enableCustom('header', 'cookie')}
              onResetGlobal={() => setField('header', 'cookie', null)}
            />
          </div>
        </div>
        <textarea
          id="task-cookie"
          rows={3}
          disabled={isInherited('header', 'cookie')}
          value={draft.header.cookie ?? globalSettings.header.cookie}
          onChange={(e) => setField('header', 'cookie', e.target.value)}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className="font-mono-num w-full break-all rounded-md border px-3 py-1.5 text-xs"
          style={getOverrideInputStyle(isInherited('header', 'cookie'))}
        />
      </div>
    </fieldset>
  );
}
