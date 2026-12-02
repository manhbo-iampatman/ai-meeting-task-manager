import type { MeetingStatus } from '../../api/types'
import { isSummaryQueued } from '../../lib/utils'

export const STATUS_INFO: Record<MeetingStatus, { label: string; className: string }> = {
  uploaded: { label: 'Đã tải lên', className: 'bg-slate-100 text-slate-600' },
  queued: { label: 'Đang chờ xử lý', className: 'bg-amber-100 text-amber-700' },
  transcribing: { label: 'Đang chuyển giọng nói', className: 'bg-sky-100 text-sky-700' },
  transcribed: { label: 'Đã có bản ghi', className: 'bg-emerald-100 text-emerald-700' },
  summarizing: { label: 'AI đang tóm tắt', className: 'bg-violet-100 text-violet-700' },
  review: { label: 'Chờ duyệt đầu việc', className: 'bg-brand-100 text-brand-700' },
  done: { label: 'Đã lên bảng', className: 'bg-emerald-100 text-emerald-700' },
  failed: { label: 'Lỗi', className: 'bg-rose-100 text-rose-700' },
}

export default function MeetingStatusBadge({ status, progress }: { status: MeetingStatus; progress?: number }) {
  const info = STATUS_INFO[status] ?? STATUS_INFO.uploaded
  const label = isSummaryQueued(status, progress) ? 'Chờ AI tóm tắt' : info.label
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${info.className}`}>
      {(status === 'queued' || status === 'transcribing' || status === 'summarizing') && (
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-current" />
      )}
      {label}
      {status === 'transcribing' && progress != null && progress > 0 && ` · ${progress}%`}
    </span>
  )
}
