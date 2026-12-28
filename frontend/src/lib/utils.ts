import { isAxiosError } from 'axios'
import type { MeetingStatus, Priority } from '../api/types'

/** Lấy thông báo lỗi dễ đọc từ response của backend. */
export function errorMessage(err: unknown, fallback = 'Đã có lỗi xảy ra'): string {
  if (isAxiosError(err)) {
    const detail = err.response?.data?.detail
    if (typeof detail === 'string') return detail
    // Lỗi 422 (sai định dạng) trả về mảng
    if (Array.isArray(detail) && detail[0]?.msg) {
      const msg = String(detail[0].msg).replace(/^Value error, /, '')
      if (msg.includes('valid email')) return 'Email không hợp lệ'
      if (msg.includes('at least')) return 'Giá trị quá ngắn'
      return msg
    }
    if (!err.response) return 'Không kết nối được máy chủ — kiểm tra mạng rồi thử lại'
    // Lỗi 5xx không kèm lý do: backend đang tắt nên lớp trung gian (Vite / Ngrok) trả lỗi thay, hoặc backend
    // lỗi bất ngờ. Trước 02/12 rơi xuống câu chung "Đã có lỗi xảy ra" (người dùng thử thật không biết vì sao)
    if (err.response.status >= 500) return 'Máy chủ chưa phản hồi được (đang tắt hoặc gặp lỗi) — thử lại sau ít phút'
  }
  return fallback
}

/** Máy chủ trả 404: thứ đang xem không còn, hoặc mình không (còn) được xem — máy chủ cố ý không phân biệt. */
export function isNotFound(err: unknown): boolean {
  return isAxiosError(err) && err.response?.status === 404
}

/** Dùng cho `retry` của useQuery: lỗi 404 thì báo ngay, không thử lại 3 lần (mất ~7 giây) như mặc định. */
export const retryUnlessNotFound = (failureCount: number, err: unknown) => !isNotFound(err) && failureCount < 3

export const PRIORITY: Record<Priority, { label: string; className: string }> = {
  high: { label: 'Cao', className: 'bg-rose-100 text-rose-700' },
  medium: { label: 'Trung bình', className: 'bg-amber-100 text-amber-700' },
  low: { label: 'Thấp', className: 'bg-slate-100 text-slate-600' },
}

/** Ngày hôm nay dạng YYYY-MM-DD theo giờ máy (không dùng toISOString vì lệch múi giờ). */
export function todayISO(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

export type DueState = 'overdue' | 'today' | 'soon' | 'later'

export function dueState(due: string | null): DueState | null {
  if (!due) return null
  const today = todayISO()
  if (due < today) return 'overdue'
  if (due === today) return 'today'
  const diff = (new Date(due).getTime() - new Date(today).getTime()) / 86400000
  return diff <= 2 ? 'soon' : 'later'
}

export function formatDate(iso: string | null): string {
  if (!iso) return ''
  const [y, m, d] = iso.slice(0, 10).split('-')
  return `${d}/${m}/${y}`
}

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString('vi-VN', { dateStyle: 'short', timeStyle: 'short' })
}

export function timeAgo(iso: string): string {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000)
  if (s < 60) return 'vừa xong'
  if (s < 3600) return `${Math.floor(s / 60)} phút trước`
  if (s < 86400) return `${Math.floor(s / 3600)} giờ trước`
  return `${Math.floor(s / 86400)} ngày trước`
}

/** 75.4 → "1:15", 3725 → "1:02:05" */
export function formatClock(sec: number | null | undefined): string {
  if (sec == null || Number.isNaN(sec)) return '--:--'
  const s = Math.floor(sec)
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const r = String(s % 60).padStart(2, '0')
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${r}` : `${m}:${r}`
}

export function formatBytes(n: number | null | undefined): string {
  if (!n) return ''
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

/**
 * Sao chép văn bản an toàn: ưu tiên Clipboard API (HTTPS/localhost),
 * tự chuyển sang textarea + execCommand('copy') khi chạy qua HTTP mạng LAN.
 */
export async function copyText(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // Dự phòng bên dưới nếu Clipboard API bị chặn hoặc không khả dụng
    }
  }
  if (typeof document === 'undefined' || !document.body) return false
  const ta = document.createElement('textarea')
  ta.value = text
  ta.setAttribute('readonly', '')
  ta.style.position = 'fixed'
  ta.style.top = '0'
  ta.style.left = '0'
  ta.style.width = '1px'
  ta.style.height = '1px'
  ta.style.opacity = '0'
  ta.style.pointerEvents = 'none'
  document.body.appendChild(ta)
  try {
    ta.focus({ preventScroll: true })
    ta.select()
    ta.setSelectionRange(0, text.length)
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    ta.remove()
  }
}

/**
 * Đã bấm Tóm tắt nhưng việc còn XẾP HÀNG chờ worker (worker đang bận cuộc họp khác / chưa bật).
 * Bấm Tóm tắt là trạng thái đổi ngay sang `summarizing` với tiến độ 0; worker nhận việc mới đặt tiến độ ≥ 5.
 */
export function isSummaryQueued(status: MeetingStatus, progress?: number): boolean {
  return status === 'summarizing' && progress === 0
}
