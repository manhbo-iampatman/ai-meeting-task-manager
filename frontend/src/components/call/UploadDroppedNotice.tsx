import { MicOff, X } from 'lucide-react'
import { useCall } from '../../stores/call'

/**
 * Ghi âm phòng họp còn dở mà máy chủ không bao giờ nhận nữa (vd. đã bị trưởng nhóm xóa khỏi nhóm) →
 * báo MỘT lần bằng thẻ nhỏ ở góc. Trước đây trình duyệt cứ 15 giây thử gửi lại mãi, không báo gì.
 */
export default function UploadDroppedNotice() {
  const message = useCall((s) => s.uploadDropped)
  if (!message) return null
  return (
    <div
      role="status"
      className="glass-blur fixed bottom-4 left-4 z-40 flex w-[min(22rem,calc(100vw-2rem))] animate-pop items-start gap-3 rounded-2xl border p-4 shadow-xl"
    >
      <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-amber-100">
        <MicOff className="size-5 text-amber-700" aria-hidden="true" />
      </span>
      <p className="min-w-0 flex-1 text-sm">{message}</p>
      <button
        type="button"
        onClick={() => useCall.getState().setUploadDropped(null)}
        className="-mt-1 -mr-1 flex size-8 shrink-0 items-center justify-center rounded-full text-slate-500 transition hover:bg-slate-100 hover:text-slate-900"
        aria-label="Đóng thông báo"
      >
        <X className="size-4" aria-hidden="true" />
      </button>
    </div>
  )
}
