import { AlertTriangle, Ban } from 'lucide-react';
import type { TaskData } from '../types/api';
import { Modal } from './Modal';

interface SkipLiveConfirmModalProps {
  task: TaskData | null;
  submitting: boolean;
  onClose: () => void;
  onConfirm: (task: TaskData) => void;
}

export function SkipLiveConfirmModal({
  task,
  submitting,
  onClose,
  onConfirm,
}: SkipLiveConfirmModalProps) {
  return (
    <Modal
      open={task !== null}
      onClose={() => {
        if (!submitting) onClose();
      }}
      title="確認「本場不錄」？"
      subtitle={
        task ? `${task.user_info.name} (#${task.room_info.room_id})` : undefined
      }
      size="sm"
      footer={
        <div className="flex w-full items-center justify-end gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="min-h-[40px] flex-1 rounded-md border px-3.5 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 sm:min-h-0 sm:flex-none"
            style={{
              borderColor: 'var(--border-strong)',
              color: 'var(--text-primary)',
            }}
          >
            取消
          </button>
          <button
            type="button"
            disabled={submitting || !task}
            onClick={() => task && onConfirm(task)}
            className="inline-flex min-h-[40px] flex-1 items-center justify-center gap-1.5 rounded-md px-3.5 py-1.5 text-xs font-semibold text-white transition-opacity hover:opacity-90 disabled:opacity-50 sm:min-h-0 sm:flex-none"
            style={{ background: 'var(--danger)' }}
          >
            <Ban aria-hidden="true" className="h-3.5 w-3.5" />
            {submitting ? '處理中...' : '確認跳過並刪半成品'}
          </button>
        </div>
      }
    >
      {task && (
        <div className="space-y-3 text-xs leading-relaxed">
          <div
            className="flex items-start gap-2.5 rounded-lg border p-3"
            style={{
              background: 'var(--danger-soft)',
              borderColor: 'var(--danger)',
              color: 'var(--danger)',
            }}
          >
            <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" />
            <div className="space-y-1">
              <p className="m-0 font-semibold">
                將立即停止本場錄製並刪除目前已錄下的半成品檔案。
              </p>
              <p className="m-0 opacity-90">
                本次已錄製的影片、彈幕與封面等半成品將被清理且無法復原。
              </p>
            </div>
          </div>

          <p className="m-0" style={{ color: 'var(--text-secondary)' }}>
            此操作僅跳過目前這一場直播，不會永久關閉「自動錄製」開關；
            <strong style={{ color: 'var(--text-primary)' }}>
              下次開播或重新推流時會自動恢復錄製
            </strong>
            ，您也可隨時點擊「恢復錄製」立即重新開始。
          </p>
        </div>
      )}
    </Modal>
  );
}
