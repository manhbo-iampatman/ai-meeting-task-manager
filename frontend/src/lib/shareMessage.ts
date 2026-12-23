import type { ExtractedTask } from '../api/types'
import { formatDate } from './utils'

/**
 * F22 — Tin nhắn kết quả cuộc họp để dán vào Zalo / Messenger (quyết định 16/11/2026).
 *
 * Nhiều người trong nhóm chưa quen mở MeetFlow, nhưng ai cũng đọc Zalo → sau khi đẩy việc lên bảng,
 * trưởng nhóm sao chép tin nhắn này dán vào nhóm chat: mỗi người thấy ngay việc của mình, kèm link vào bảng.
 * Việc được gom theo người làm để dễ đọc trên điện thoại.
 */
export function buildShareMessage(
  meeting: { title: string; meeting_date: string },
  pushed: ExtractedTask[],
  link: string,
): string {
  const groups = new Map<string, ExtractedTask[]>()
  for (const t of pushed) {
    const who = t.assignee?.full_name ?? t.assignee_name ?? 'Chưa có người làm'
    groups.set(who, [...(groups.get(who) ?? []), t])
  }
  // Người có tên đứng trước, "Chưa có người làm" xuống cuối
  const people = [...groups.keys()].sort((a, b) =>
    a === 'Chưa có người làm' ? 1 : b === 'Chưa có người làm' ? -1 : a.localeCompare(b, 'vi'),
  )
  const lines = [`📋 Việc sau cuộc họp “${meeting.title}” (${formatDate(meeting.meeting_date)})`, '']
  for (const who of people) {
    lines.push(`👤 ${who}`)
    for (const t of groups.get(who)!) {
      const due = t.due_date ? ` — hạn ${formatDate(t.due_date)}${t.due_approximate ? ' (ước lượng)' : ''}` : ''
      lines.push(`  • ${t.title}${due}`)
    }
    lines.push('')
  }
  lines.push(`👉 Xem và cập nhật trên MeetFlow: ${link}`)
  return lines.join('\n')
}
