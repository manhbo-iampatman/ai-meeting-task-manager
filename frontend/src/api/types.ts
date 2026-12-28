// Kiểu dữ liệu khớp với schema (Pydantic) ở backend

export type User = {
  id: number
  email: string
  full_name: string
  avatar_url: string | null
}

/** Thông tin của chính mình (GET/PATCH /auth/me) — có thêm cài đặt riêng */
export type Me = User & {
  /** Công tắc "Nhận email thông báo" (F23–F25) */
  email_notifications: boolean
}

export type TokenResponse = { access_token: string; token_type: string; user: User }

export type AuthConfig = { google_client_id: string | null }

export type Priority = 'low' | 'medium' | 'high'

export type Member = {
  user: User
  role: 'owner' | 'member'
  nicknames: string[]
  joined_at: string
}

export type BoardBrief = { id: number; name: string }

export type WorkspaceSummary = {
  id: number
  name: string
  my_role: 'owner' | 'member'
  member_count: number
  board_count: number
}

export type PendingInvite = {
  id: number
  user: User
  created_at: string
}

export type WorkspaceDetail = {
  id: number
  name: string
  owner_id: number
  invite_code: string
  my_role: 'owner' | 'member'
  members: Member[]
  pending_invites: PendingInvite[]
  boards: BoardBrief[]
}

export type Task = {
  id: number
  board_id: number
  column_id: number
  title: string
  description: string | null
  assignee: User | null
  /** F20: người làm chưa có tài khoản, giao theo tên chữ ("Su"). Chỉ có khi `assignee` trống */
  assignee_name: string | null
  /** F18: thẻ được tạo từ cuộc họp nào (null = tạo tay) */
  meeting_id: number | null
  due_date: string | null // "YYYY-MM-DD"
  priority: Priority
  position: number
  created_by: number | null
  created_at: string
  updated_at: string
  comment_count: number
}

export type Column = {
  id: number
  name: string
  position: number
  is_done: boolean
  tasks: Task[]
}

export type BoardDetail = {
  id: number
  workspace_id: number
  workspace_name: string
  /** Trưởng nhóm — được kéo / sửa / xóa mọi thẻ */
  owner_id: number | null
  name: string
  columns: Column[]
  members: User[]
}

export type Comment = {
  id: number
  task_id: number
  user: User
  content: string
  created_at: string
}

/** F18: cuộc họp + câu nói đã sinh ra thẻ */
export type TaskSource = {
  meeting_id: number
  meeting_title: string
  meeting_date: string
  evidence_quote: string | null
  evidence_start: number | null
}

export type TaskDetail = Task & { comments: Comment[]; column_name: string; source: TaskSource | null }

export type MyTask = Task & {
  board_name: string
  workspace_id: number
  workspace_name: string
  column_name: string
  is_done: boolean
}

export type Notification = {
  id: number
  type:
    | 'workspace_invite'
    | 'invite_accepted'
    | 'task_assigned'
    | 'task_completed'
    | 'task_due_soon'
    | 'task_overdue'
    | 'name_claimed'
    | 'name_claimed_member'
    | 'name_claim_undone'
  payload: {
    task_id?: number
    task_title?: string
    board_id?: number
    board_name?: string
    workspace_id: number
    actor_name?: string
    due_date?: string | null
    // Mời vào nhóm bằng email
    inviter_id?: number
    inviter_name?: string
    status?: 'pending' | 'accepted' | 'declined' | 'expired'
    // F21: tự nhận tên
    claim_id?: number
    workspace_name?: string
    name?: string
    task_count?: number
    draft_count?: number
    claimer_name?: string
    undone?: boolean
  }
  is_read: boolean
  created_at: string
}

// ---- F21: tên chưa có người nhận ----
export type PendingName = {
  key: string
  name: string
  variants: string[]
  tasks: { id: number; title: string; board_id: number; board_name: string; due_date: string | null }[]
  drafts: { id: number; title: string; meeting_id: number; meeting_title: string; status: 'pending' | 'rejected' }[]
  /** Giống tên / biệt danh của người đang xem → gợi ý "Bạn có phải là … không?" */
  suggested: boolean
}

export type NameClaim = { id: number; name: string; task_count: number; draft_count: number; added_nickname: string | null }

export type NotificationList = { unread_count: number; items: Notification[] }

// ---- Cuộc họp (Giai đoạn 3) ----
export type MeetingStatus =
  | 'uploaded'
  | 'queued'
  | 'transcribing'
  | 'transcribed'
  | 'summarizing'
  | 'review'
  | 'done'
  | 'failed'

export type Segment = {
  start: number | null
  end: number | null
  text: string
  /** Online Meeting: họ tên người nói câu này (mỗi người ghi bằng mic của mình nên biết chắc) */
  speaker?: string | null
  speaker_id?: number | null
  track_id?: number | null
  rms?: number | null
}

export type Transcript = {
  full_text: string
  segments: Segment[]
  language: string | null
  stt_model: string | null
  duration_sec: number | null
  processing_sec: number | null
  edited: boolean
  updated_at: string
}

export type Meeting = {
  id: number
  workspace_id: number
  title: string
  meeting_date: string
  /** online = phòng họp trực tuyến "Online Meeting" (Giai đoạn 6) */
  source_type: 'audio' | 'recording' | 'text' | 'online'
  status: MeetingStatus
  progress: number
  error: string | null
  /** Thông báo phụ trong lúc xử lý, vd. "Mô hình … quá tải, đã chuyển sang mô hình dự phòng…" */
  status_note: string | null
  audio_filename: string | null
  audio_size: number | null
  created_by: number | null
  created_at: string
  duration_sec: number | null
}

// ---- Tóm tắt & đầu việc do AI trích xuất (Giai đoạn 4) ----
export type MeetingSummary = {
  topic: string
  key_points: string[]
  decisions: string[]
  open_issues: string[]
  /** Mô hình THỰC SỰ đã viết biên bản */
  llm_model: string | null
  /** Mô hình chính bị bỏ qua vì quá tải / hết hạn mức → biên bản do mô hình dự phòng viết. null = bình thường */
  fallback_from: string | null
  chunk_count: number
  processing_sec: number | null
  created_at: string
  /** Bản ghi đã bị sửa sau khi tóm tắt → biên bản có thể không còn khớp */
  stale: boolean
}

/** Kết quả ghép tên: khớp hẳn / khớp khi bỏ dấu / gần giống / trùng nhiều người / người nói tự nhận / cả nhóm /
 * không khớp / người duyệt tự chọn (GĐ5) / người đó tự nhận tên (F21) */
export type AssigneeMatch =
  | 'exact'
  | 'no_accent'
  | 'fuzzy'
  | 'ambiguous'
  | 'self'
  | 'group'
  | 'none'
  | 'manual'
  | 'claimed'
  /** Online Meeting: người nói tự nhận việc, biết chắc là ai nhờ ghi âm riêng */
  | 'speaker'

export type ExtractedTask = {
  id: number
  position: number
  title: string
  raw_assignee: string | null
  assignee: User | null
  assignee_match: AssigneeMatch
  assignee_score: number
  assignee_candidates: number[]
  due_text: string | null
  due_date: string | null
  due_approximate: boolean
  priority: Priority
  evidence_quote: string
  evidence_found: boolean
  evidence_segment: number | null
  evidence_start: number | null
  /** pending = chờ duyệt · accepted = đã lên bảng · rejected = bị bỏ tick lúc đẩy (vẫn đẩy lại được) */
  status: 'pending' | 'accepted' | 'rejected'
  /** F20: tên chữ dùng khi đẩy lên bảng nếu chưa chọn tài khoản */
  assignee_name: string | null
  /** Có tick "đưa lên bảng" */
  selected: boolean
  task_id: number | null
  task_board_id: number | null
  /** Tóm tắt lại sau khi đã đẩy: giống một thẻ đã có trên bảng */
  duplicate_of_task_id: number | null
}

export type DraftInput = {
  title?: string
  assignee_id?: number | null
  assignee_name?: string | null
  due_date?: string | null
  priority?: Priority
  selected?: boolean
}

export type MeetingDetail = Meeting & {
  has_audio: boolean
  transcript: Transcript | null
  summary: MeetingSummary | null
  extracted_tasks: ExtractedTask[]
  /** Người đang xem được duyệt + đẩy lên bảng (trưởng nhóm hoặc người tải cuộc họp lên) */
  can_review: boolean
  /** Online Meeting: ghi âm của từng người */
  tracks: MeetingTrack[]
}

// ---- Phòng họp trực tuyến "Online Meeting" (Giai đoạn 6) ----
export type RecordingState = 'idle' | 'on' | 'stopped'

export type Room = {
  code: string
  workspace_id: number
  workspace_name: string
  title: string
  status: 'open' | 'ended'
  /** Chủ phòng HIỆN TẠI (có thể đổi giữa buổi: chủ phòng rời / vắng quá 1 phút thì nhượng quyền) */
  host: User | null
  /** Trưởng nhóm — luôn điều khiển được phòng dù không phải chủ phòng */
  owner_id: number | null
  /** idle = chưa ghi · on = đang ghi · stopped = đã dừng (buổi đó không ghi lại được) */
  recording: RecordingState
  recording_started_at: string | null
  /** Cuộc họp sinh ra sau khi phòng kết thúc (null = không ghi âm) */
  meeting_id: number | null
  created_at: string
  is_member: boolean
  /** Đã bị trưởng nhóm xóa khỏi nhóm và chưa được mời lại → bấm "Vào phòng" sẽ bị từ chối */
  blocked: boolean
  is_host: boolean
  /** Được bắt đầu / dừng ghi và kết thúc phòng: chủ phòng + trưởng nhóm */
  can_control: boolean
}

export type RoomJoin = {
  room: Room
  token: string
  /** Địa chỉ LiveKit Cloud (`wss://...`); `null` = đi qua cùng địa chỉ web như trong mạng LAN */
  livekit_url?: string | null
  joined_workspace: boolean
}

export type MeetingTrack = {
  id: number
  user_id: number | null
  speaker_name: string
  /** Trình duyệt của người này đã gửi hết ghi âm chưa */
  finished: boolean
  has_audio: boolean
  merged: boolean
  /** Có ghi âm đến muộn đang chờ người duyệt bấm "Bổ sung" */
  pending: boolean
  /** Nhận dạng ghi âm của người này bị lỗi → bản ghi đang THIẾU lời của họ (null = không lỗi) */
  stt_error?: string | null
}
