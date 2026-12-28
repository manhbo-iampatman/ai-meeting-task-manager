import { useQueryClient } from '@tanstack/react-query'
import type { Meeting, MeetingDetail } from '../api/types'
import { useRealtime } from './useRealtime'

type MeetingEvent = {
  type: string
  meeting_id: number
  status?: Meeting['status']
  progress?: number
  status_note?: string | null
}

/**
 * Theo dõi tiến độ xử lý cuộc họp của 1 nhóm (worker AI → Redis → backend → đây).
 *
 * - Sự kiện chỉ đổi % tiến độ / thông báo phụ → sửa thẳng vào cache (không gọi API) cho thanh tiến độ chạy mượt.
 * - Sự kiện đổi trạng thái (vd. xong / lỗi) → tải lại dữ liệu đầy đủ (có bản ghi văn bản).
 */
export function useWorkspaceSocket(workspaceId: number | undefined) {
  const qc = useQueryClient()
  return useRealtime(
    workspaceId ? `workspaces/${workspaceId}` : null,
    (raw) => {
      const msg = raw as MeetingEvent
      if (msg.type === 'meeting_deleted') {
        qc.invalidateQueries({ queryKey: ['meetings', workspaceId] })
        qc.invalidateQueries({ queryKey: ['meeting', msg.meeting_id] })
        return
      }
      if (msg.type === 'names_updated') {
        // F21: có người nhận tên / hoàn tác / thêm việc giao theo tên → tải lại danh sách + đầu việc nháp
        qc.invalidateQueries({ queryKey: ['pending-names', workspaceId] })
        qc.invalidateQueries({ queryKey: ['workspace', workspaceId] })
        qc.invalidateQueries({ queryKey: ['meeting'] })
        return
      }
      if (msg.type === 'room_updated') {
        // GĐ6: có người mở / kết thúc phòng Online Meeting, hoặc bật / dừng ghi âm
        qc.invalidateQueries({ queryKey: ['room', workspaceId] })
        qc.invalidateQueries({ queryKey: ['room-info'] })
        qc.invalidateQueries({ queryKey: ['meetings', workspaceId] })
        return
      }
      if (msg.type === 'members_updated') {
        // Có người vào nhóm qua link phòng họp
        qc.invalidateQueries({ queryKey: ['workspace', workspaceId] })
        return
      }
      if (msg.type !== 'meeting_updated') return

      const patch = (m: Meeting) =>
        m.id === msg.meeting_id
          ? {
              ...m,
              status: msg.status ?? m.status,
              progress: msg.progress ?? m.progress,
              status_note: msg.status_note !== undefined ? msg.status_note : m.status_note,
            }
          : m

      const cachedDetail = qc.getQueryData<MeetingDetail>(['meeting', msg.meeting_id])
      const cachedListItem = qc
        .getQueryData<Meeting[]>(['meetings', workspaceId])
        ?.find((m) => m.id === msg.meeting_id)
      const prevStatus = cachedDetail?.status ?? cachedListItem?.status
      const isProgressTick =
        prevStatus !== undefined &&
        prevStatus === msg.status &&
        (msg.status === 'transcribing' || msg.status === 'summarizing')

      qc.setQueryData<MeetingDetail>(['meeting', msg.meeting_id], (old) => old && { ...old, ...patch(old) })
      qc.setQueryData<Meeting[]>(['meetings', workspaceId], (old) => old?.map(patch))

      if (!isProgressTick) {
        qc.invalidateQueries({ queryKey: ['meeting', msg.meeting_id] })
        qc.invalidateQueries({ queryKey: ['meetings', workspaceId] })
      }
    },
    () => {
      qc.invalidateQueries({ queryKey: ['workspace', workspaceId] })
      qc.invalidateQueries({ queryKey: ['meetings', workspaceId] })
      qc.invalidateQueries({ queryKey: ['room', workspaceId] })
      qc.invalidateQueries({ queryKey: ['pending-names', workspaceId] })
      qc.invalidateQueries({ queryKey: ['meeting'] })
    },
    () => {
      // Máy chủ cắt kết nối: mình vừa bị xóa khỏi nhóm / tự rời nhóm ở tab khác (28/12). Bỏ dữ liệu nhóm đang
      // giữ và hỏi lại máy chủ → trang nhóm, trang cuộc họp đang mở nhận 404 và đổi sang câu báo.
      // Cuộc họp chỉ đánh dấu cũ (không bỏ): trang cuộc họp cần dữ liệu cũ để biết nó thuộc nhóm nào.
      qc.resetQueries({ queryKey: ['workspace', workspaceId] })
      qc.invalidateQueries({ queryKey: ['meeting'] })
      qc.invalidateQueries({ queryKey: ['workspaces'] })
    },
  )
}
