import { useEffect, useState } from 'react';
import { AlertTriangle, Ban, FolderCheck } from 'lucide-react';
import type { TaskData } from '../types/api';
import { Modal } from './Modal';

interface SkipLiveConfirmModalProps {
  task: TaskData | null;
  submitting: boolean;
  onClose: () => void;
  onConfirm: (
    task: TaskData,
    deleteFiles: boolean,
    autoResumeOnTitleChange: boolean
  ) => void;
}

export function SkipLiveConfirmModal({
  task,
  submitting,
  onClose,
  onConfirm,
}: SkipLiveConfirmModalProps) {
  const [pendingMode, setPendingMode] = useState<'keep' | 'delete' | null>(null);
  const [autoResumeOnTitleChange, setAutoResumeOnTitleChange] = useState(true);
  const isRecording = task?.task_status.running_status === 'recording';
  const taskRoomId = task?.room_info.room_id ?? null;

  useEffect(() => {
    if (!submitting || !task) {
      setPendingMode(null);
    }
  }, [submitting, task]);

  useEffect(() => {
    setAutoResumeOnTitleChange(true);
  }, [taskRoomId]);

  const handleAction = (deleteFiles: boolean) => {
    if (!task || submitting) return;
    setPendingMode(deleteFiles ? 'delete' : 'keep');
    onConfirm(task, deleteFiles, autoResumeOnTitleChange);
  };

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
      size={isRecording ? 'md' : 'sm'}
      footer={
        isRecording ? (
          <div className="flex w-full flex-col-reverse gap-2 sm:flex-row sm:items-center sm:justify-end">
            <button
              type="button"
              disabled={submitting}
              onClick={onClose}
              className="min-h-[40px] cursor-pointer rounded-md border px-3.5 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-0"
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
              onClick={() => handleAction(false)}
              className="inline-flex min-h-[40px] cursor-pointer items-center justify-center gap-1.5 rounded-md border px-3.5 py-1.5 text-xs font-semibold transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-0"
              style={{
                borderColor: 'var(--accent)',
                color: 'var(--accent)',
                background: 'var(--bg-surface)',
              }}
            >
              <FolderCheck aria-hidden="true" className="h-3.5 w-3.5" />
              {submitting && pendingMode === 'keep'
                ? '處理中...'
                : '停止並保留已錄檔案'}
            </button>
            <button
              type="button"
              disabled={submitting || !task}
              onClick={() => handleAction(true)}
              className="inline-flex min-h-[40px] cursor-pointer items-center justify-center gap-1.5 rounded-md px-3.5 py-1.5 text-xs font-semibold text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-0"
              style={{ background: 'var(--danger)' }}
            >
              <Ban aria-hidden="true" className="h-3.5 w-3.5" />
              {submitting && pendingMode === 'delete'
                ? '處理中...'
                : '停止並刪除已錄檔案'}
            </button>
          </div>
        ) : (
          <div className="flex w-full items-center justify-end gap-2">
            <button
              type="button"
              disabled={submitting}
              onClick={onClose}
              className="min-h-[40px] flex-1 cursor-pointer rounded-md border px-3.5 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-0 sm:flex-none"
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
              onClick={() => handleAction(true)}
              className="inline-flex min-h-[40px] flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-md px-3.5 py-1.5 text-xs font-semibold text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-0 sm:flex-none"
              style={{ background: 'var(--danger)' }}
            >
              <Ban aria-hidden="true" className="h-3.5 w-3.5" />
              {submitting && pendingMode === 'delete'
                ? '處理中...'
                : '確認本場不錄'}
            </button>
          </div>
        )
      }
    >
      {task && (
        <div className="space-y-3 text-xs leading-relaxed">
          {isRecording ? (
            <>
              <div
                className="space-y-2 rounded-lg border p-3"
                style={{
                  background: 'var(--bg-elevated)',
                  borderColor: 'var(--border-subtle)',
                  color: 'var(--text-secondary)',
                }}
              >
                <p className="m-0 font-semibold" style={{ color: 'var(--text-primary)' }}>
                  本場直播正在錄製中，請選擇如何處理目前已錄下的檔案：
                </p>
                <ul className="m-0 list-disc space-y-1 pl-4">
                  <li>
                    <strong style={{ color: 'var(--text-primary)' }}>
                      停止並保留已錄檔案
                    </strong>
                    ：保留目前已錄製的影片、外部 .xml 彈幕與封面，並正常送入轉檔佇列轉封裝為 MP4。
                  </li>
                  <li>
                    <strong style={{ color: 'var(--danger)' }}>
                      停止並刪除已錄檔案
                    </strong>
                    ：立即清理目前已錄下的外部影片、.xml 彈幕與封面半成品（刪除後無法復原）。
                  </li>
                </ul>
              </div>

              <div
                className="flex items-start gap-2 rounded-lg border p-2.5"
                style={{
                  background: 'var(--bg-canvas)',
                  borderColor: 'var(--border-subtle)',
                  color: 'var(--text-secondary)',
                }}
              >
                <AlertTriangle
                  aria-hidden="true"
                  className="mt-0.5 h-4 w-4 shrink-0"
                  style={{ color: 'var(--accent)' }}
                />
                <p className="m-0">
                  兩種方式皆會於背景持續收存內部彈幕與流水（本場互動統計與觀眾反查完整保留），且不會永久關閉「自動錄製」開關；
                  <strong style={{ color: 'var(--text-primary)' }}>
                    下次開播或重新推流時會自動恢復錄製
                  </strong>
                  ，您也可隨時點擊「恢復錄製」無縫接回同一場。
                </p>
              </div>
            </>
          ) : (
            <div
              className="flex items-start gap-2.5 rounded-lg border p-3"
              style={{
                background: 'var(--bg-elevated)',
                borderColor: 'var(--border-subtle)',
                color: 'var(--text-secondary)',
              }}
            >
              <AlertTriangle
                aria-hidden="true"
                className="mt-0.5 h-4 w-4 shrink-0"
                style={{ color: 'var(--accent)' }}
              />
              <div className="space-y-1">
                <p className="m-0 font-semibold" style={{ color: 'var(--text-primary)' }}>
                  將跳過本場直播的影片錄製，並於背景持續收存內部彈幕與流水。
                </p>
                <p className="m-0">
                  此操作不會永久關閉「自動錄製」開關；
                  <strong style={{ color: 'var(--text-primary)' }}>
                    下次開播或重新推流時會自動恢復
                  </strong>
                  ，您也可隨時點擊「恢復錄製」立即開始錄影並歸於同一場。
                </p>
              </div>
            </div>
          )}

          <label
            className="flex cursor-pointer items-start gap-2.5 rounded-lg border p-2.5 transition-colors hover:bg-[var(--bg-hover)]"
            style={{
              background: 'var(--bg-elevated)',
              borderColor: 'var(--border-subtle)',
            }}
          >
            <input
              type="checkbox"
              checked={autoResumeOnTitleChange}
              disabled={submitting}
              onChange={(e) => setAutoResumeOnTitleChange(e.target.checked)}
              className="mt-0.5 h-3.5 w-3.5 shrink-0 cursor-pointer accent-[var(--accent)]"
            />
            <span className="min-w-0 space-y-0.5">
              <span
                className="block font-medium"
                style={{ color: 'var(--text-primary)' }}
              >
                主播更改標題時自動恢復錄製
              </span>
              <span
                className="block text-[11px]"
                style={{ color: 'var(--text-muted)' }}
              >
                若主播更改標題且未命中標題過濾規則，將自動取消跳過並恢復錄製
              </span>
            </span>
          </label>
        </div>
      )}
    </Modal>
  );
}
