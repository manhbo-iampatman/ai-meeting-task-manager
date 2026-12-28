import { create } from 'zustand'

/** Câu báo khi đang xem trang của một nhóm thì bị xóa khỏi nhóm / tự rời nhóm ở tab khác (người dùng chọn 28/12) */
export const NO_LONGER_MEMBER_TEXT = 'Bạn không còn ở trong nhóm này.'

type AccessState = {
  /** Các kênh realtime (vd. "workspaces/3", "boards/7") mà máy chủ vừa CHỦ ĐỘNG cắt kết nối (mã 1008) */
  lost: Record<string, true>
  setLost: (path: string, lost: boolean) => void
}

/**
 * Ghi nhớ kênh realtime nào vừa bị máy chủ cắt vì mình không còn quyền (xem `useRealtime`).
 *
 * Khi trưởng nhóm xóa một thành viên, máy chủ đóng ngay các kết nối realtime của người đó. Trước 28/12 trang
 * đang mở không làm gì nên vẫn hiện nội dung cũ (còn tên mình, còn nút "Tham gia phòng") tới khi chuyển trang.
 * Giờ trang hỏi lại máy chủ; máy chủ trả 404 VÀ kênh nằm trong danh sách này → hiện `NO_LONGER_MEMBER_TEXT`.
 * Cần cả hai điều kiện vì mã 1008 cũng xảy ra khi xác thực kết nối quá chậm, còn 404 cũng xảy ra khi
 * bảng / cuộc họp bị xóa. Kết nối lại được (vd. được mời lại) thì kênh tự ra khỏi danh sách.
 */
export const useAccess = create<AccessState>()((set) => ({
  lost: {},
  setLost: (path, lost) =>
    set((s) => {
      if (!!s.lost[path] === lost) return s
      const next = { ...s.lost }
      if (lost) next[path] = true
      else delete next[path]
      return { lost: next }
    }),
}))

/** Máy chủ vừa cắt kết nối realtime của kênh này. */
export const useLostAccess = (path: string | null) => useAccess((s) => !!path && !!s.lost[path])
