import { create } from 'zustand'
// Chỉ lấy KIỂU dữ liệu (bị xóa khi build) → trang chính không phải tải thư viện LiveKit
import type { LocalUserChoices } from '@livekit/components-react'
import type { Room } from '../api/types'

/** Cuộc họp đang tham gia: vé vào LiveKit + mic / cam đã chọn ở màn hình chờ + thông tin phòng lúc vào. */
export type CallSession = {
  code: string
  token: string
  livekitUrl?: string | null
  choices: LocalUserChoices
  room: Room
  /** Khử ồn mạnh của trình duyệt. Mặc định tắt (false) khi đeo tai nghe để giữ rõ phụ âm tiếng Việt. */
  noiseSuppression?: boolean
}

/** left: mình bấm rời · ended: buổi họp bị kết thúc · lost: mất kết nối · removed: bị đưa ra vì không còn ở trong nhóm */
export type CallEndReason = 'left' | 'ended' | 'lost' | 'removed'
/** Câu báo cho lý do `removed` — dùng chung ở trang phòng họp và thẻ báo ở góc */
export const CALL_REMOVED_TEXT = 'Bạn đã bị đưa ra khỏi phòng họp vì không còn ở trong nhóm này.'
export type CallEnd = { code: string; title: string; reason: CallEndReason; message?: string }

/** Vị trí ô họp thu nhỏ: khoảng cách (px) tới mép phải và mép dưới màn hình. */
export type MiniPos = { right: number; bottom: number }

type CallState = {
  session: CallSession | null
  /** Tùy chọn "Khử ồn mạnh" (mặc định false: giữ nguyên phụ âm tiếng Việt; bật khi ngồi chỗ ồn / quạt to). */
  noiseSuppression: boolean
  /** Cuộc họp vừa kết thúc / rời / rớt mạng — để báo cho người dùng ở trang đang mở */
  ended: CallEnd | null
  miniPos: MiniPos | null
  start: (s: CallSession) => void
  finish: (e: CallEnd | null) => void
  clearEnded: () => void
  setMiniPos: (p: MiniPos) => void
  setNoiseSuppression: (enabled: boolean) => void
  /** Trình duyệt đang CHẶN mic / camera của MeetFlow (người dùng đã bấm "Chặn" khi được hỏi). */
  blocked: { mic: boolean; camera: boolean }
  /** Đang mở hộp hướng dẫn bật lại quyền cho thiết bị nào */
  deviceHelp: DeviceKind | null
  setBlocked: (kind: DeviceKind, blocked: boolean) => void
  openDeviceHelp: (kind: DeviceKind | null) => void
  /** Ghi âm phòng họp còn dở bị BỎ vì máy chủ không bao giờ nhận nữa (vd. đã bị xóa khỏi nhóm) → báo một lần */
  uploadDropped: string | null
  setUploadDropped: (message: string | null) => void
}

export type DeviceKind = 'mic' | 'camera'

/**
 * Cuộc họp Online Meeting đang diễn ra (phương án B).
 *
 * Kết nối LiveKit KHÔNG gắn với trang phòng họp nữa mà gắn với cả ứng dụng (xem `CallHost`):
 * đổi sang trang khác (vuốt / bấm Quay lại, mở bảng Kanban…) thì cuộc họp vẫn chạy, chỉ thu nhỏ thành
 * ô nổi ở góc màn hình. Cố ý KHÔNG lưu xuống trình duyệt: tải lại trang là rời phòng (vé chỉ dùng một lần).
 */
export const useCall = create<CallState>()((set) => ({
  session: null,
  noiseSuppression: false,
  ended: null,
  miniPos: null,
  blocked: { mic: false, camera: false },
  deviceHelp: null,
  uploadDropped: null,
  start: (session) =>
    set((s) => {
      const noiseSuppression = session.noiseSuppression ?? s.noiseSuppression
      return {
        session: { ...session, noiseSuppression },
        noiseSuppression,
        ended: null,
        blocked: { mic: false, camera: false },
        deviceHelp: null,
      }
    }),
  finish: (ended) => set({ session: null, ended, deviceHelp: null }),
  setBlocked: (kind, value) => set((s) => (s.blocked[kind] === value ? s : { blocked: { ...s.blocked, [kind]: value } })),
  openDeviceHelp: (deviceHelp) => set({ deviceHelp }),
  setUploadDropped: (uploadDropped) => set({ uploadDropped }),
  clearEnded: () => set({ ended: null }),
  setMiniPos: (miniPos) => set({ miniPos }),
  setNoiseSuppression: (noiseSuppression) =>
    set((s) => ({
      noiseSuppression,
      session: s.session ? { ...s.session, noiseSuppression } : null,
    })),
}))
