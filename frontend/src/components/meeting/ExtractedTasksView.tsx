import { createContext, useContext, useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { ArrowRight, Check, CircleCheck, Copy, Play, RotateCw, TriangleAlert, Upload } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { getMeeting, pushToBoard, updateDraft } from '../../api/endpoints'
import type { BoardBrief, DraftInput, ExtractedTask, MeetingDetail, Priority, User } from '../../api/types'
import { buildShareMessage } from '../../lib/shareMessage'
import { copyText, errorMessage, formatClock, formatDate, PRIORITY } from '../../lib/utils'
import AssigneePicker from '../AssigneePicker'
import Avatar from '../Avatar'
import { Button, ErrorText } from '../ui'

/** Cuộc họp Online Meeting: bản ghi có tên người nói → đại từ ("em", "anh") còn sót lại nghĩa là
 * người nói GIAO việc cho ai đó không rõ, chứ không phải tự nhận. */
const SpeakersKnown = createContext(false)

const chip = 'rounded-full px-2 py-0.5 text-xs font-medium'
const field = 'rounded-lg border border-slate-300 bg-field px-2.5 py-1.5 text-sm outline-none focus:border-brand-500'

/** Người làm (chế độ chỉ xem): ghép được tài khoản hay chưa, và vì sao chưa. */
function Assignee({ t }: { t: ExtractedTask }) {
  const speakersKnown = useContext(SpeakersKnown)
  if (t.assignee) {
    const heard = t.assignee_match === 'fuzzy' || t.assignee_match === 'no_accent'
    return (
      <span className="inline-flex items-center gap-1.5">
        <Avatar user={t.assignee} size="sm" />
        <span className="text-slate-700">{t.assignee.full_name}</span>
        {heard && (
          <span className="text-xs text-amber-600" title="Tên trong bản ghi không trùng hẳn, hệ thống ghép theo tên gần giống nhất">
            (nghe là “{t.raw_assignee}”)
          </span>
        )}
        {t.assignee_match === 'claimed' && <span className="text-xs text-slate-400">(đã tự nhận tên)</span>}
        {t.assignee_match === 'speaker' && (
          <span className="text-xs text-emerald-600" title="Biết chắc ai nói câu này vì mỗi người ghi âm bằng mic của mình">
            (người nói tự nhận)
          </span>
        )}
      </span>
    )
  }
  if (t.assignee_match === 'ambiguous') {
    return (
      <span className={`${chip} bg-amber-100 text-amber-800`} title="Nhóm có nhiều người trùng tên này. Chọn người làm ở bước duyệt.">
        “{t.raw_assignee}” trùng nhiều thành viên
      </span>
    )
  }
  if (t.assignee_name) {
    return (
      <span
        className={`${chip} border border-dashed border-slate-400 glass text-slate-700`}
        title="Chưa có tài khoản. Người này vào nhóm và bấm nhận tên thì việc chuyển sang họ."
      >
        {t.assignee_name} · chưa có tài khoản
      </span>
    )
  }
  if (t.assignee_match === 'self')
    return (
      <span
        className={`${chip} bg-amber-100 text-amber-800`}
        title={
          speakersKnown
            ? 'Người nói giao việc bằng đại từ mà không gọi tên, nên hệ thống không đoán. Chọn người làm ở bước duyệt.'
            : 'Bản ghi không cho biết ai là người nói câu này, nên hệ thống không đoán. Chọn người làm ở bước duyệt.'
        }
      >
        {speakersKnown ? 'Giao bằng đại từ' : 'Người nói tự nhận'} (“{t.raw_assignee}”)
      </span>
    )
  if (t.assignee_match === 'group') return <span className={`${chip} bg-slate-100 text-slate-600`}>Cả nhóm (“{t.raw_assignee}”)</span>
  return <span className={`${chip} bg-slate-100 text-slate-500`}>Chưa rõ người làm</span>
}

/** Gợi ý dưới ô chọn người làm: AI đã nghe được gì. */
function AiHint({ t }: { t: ExtractedTask }) {
  const speakersKnown = useContext(SpeakersKnown)
  const raw = t.raw_assignee
  let msg: string | null = null
  if (t.assignee_match === 'self')
    msg = speakersKnown
      ? `AI nghe “${raw}”: việc được giao bằng đại từ, không gọi tên — hãy chọn người làm.`
      : `AI nghe “${raw}”: người nói tự nhận việc, bản ghi không cho biết là ai.`
  else if (t.assignee_match === 'speaker') msg = 'Người nói tự nhận việc này — biết chắc là ai vì mỗi người ghi âm bằng mic của mình.'
  else if (t.assignee_match === 'group') msg = `AI nghe “${raw}”: giao cho cả nhóm.`
  else if (t.assignee_match === 'ambiguous') msg = `“${raw}” trùng nhiều thành viên — hãy chọn đúng người.`
  else if ((t.assignee_match === 'fuzzy' || t.assignee_match === 'no_accent') && t.assignee) msg = `Ghép theo tên gần giống: AI nghe “${raw}”.`
  else if (t.assignee_match === 'claimed') msg = 'Người này đã tự nhận tên.'
  else if (!t.assignee && t.assignee_name)
    msg = `Chưa có tài khoản → giao theo tên “${t.assignee_name}”. Người đó vào nhóm và bấm nhận tên là việc chuyển sang họ.`
  return msg ? <p className="mt-1 text-[11px] leading-snug text-slate-500">{msg}</p> : null
}

function DueView({ t }: { t: ExtractedTask }) {
  if (t.due_date) {
    return (
      <span className="inline-flex flex-wrap items-center gap-1.5">
        <span className="font-medium text-slate-700">{formatDate(t.due_date)}</span>
        {t.due_text && <span className="text-xs text-slate-400">“{t.due_text}”</span>}
        {t.due_approximate && <ApproxChip />}
      </span>
    )
  }
  if (t.due_text) return <span className="text-xs text-amber-700">“{t.due_text}” · chưa đổi được sang ngày</span>
  return <span className="text-xs text-slate-400">Không nói hạn</span>
}

function ApproxChip() {
  return (
    <span
      className={`${chip} bg-amber-100 text-amber-800`}
      title="Cách nói không chỉ rõ ngày, hệ thống ước lượng theo quy ước (vd. cuối tuần = Chủ nhật). Hãy kiểm tra lại."
    >
      ước lượng
    </span>
  )
}

function Evidence({ t, onPlay }: { t: ExtractedTask; onPlay: ((sec: number) => void) | null }) {
  if (!t.evidence_quote) return null
  return (
    <div className={`rounded-lg px-3 py-2 text-sm ${t.evidence_found ? 'bg-slate-50 text-slate-600' : 'bg-rose-50 text-rose-700'}`}>
      <div className="flex items-start gap-2">
        {onPlay && t.evidence_start != null && (
          <button
            type="button"
            onClick={() => onPlay(t.evidence_start!)}
            className="mt-0.5 shrink-0 rounded px-1.5 py-0.5 font-mono text-xs text-brand-600 hover:bg-brand-100"
            title="Nghe lại câu này"
          >
            <Play className="mr-0.5 inline size-3 align-[-1px]" aria-hidden="true" />
            {formatClock(t.evidence_start)}
          </button>
        )}
        <p className="italic leading-relaxed">“{t.evidence_quote}”</p>
      </div>
      {!t.evidence_found && (
        <p className="mt-1 text-xs font-medium not-italic">
          <TriangleAlert className="mr-1 inline size-3.5 align-[-2px]" aria-hidden="true" />
          Không tìm thấy câu này trong bản ghi — có thể AI suy diễn. Hãy kiểm tra kỹ trước khi duyệt.
        </p>
      )}
    </div>
  )
}

/** Một đầu việc ở chế độ DUYỆT: tick, sửa tiêu đề / người làm / hạn / ưu tiên. Mỗi thay đổi lưu ngay. */
function DraftEditor({
  t,
  members,
  dupBoardId,
  busy,
  onSave,
  onPlay,
}: {
  t: ExtractedTask
  members: User[]
  dupBoardId: number | null
  busy: boolean
  onSave: (body: DraftInput) => void
  onPlay: ((sec: number) => void) | null
}) {
  const [title, setTitle] = useState(t.title)
  const [prevTitle, setPrevTitle] = useState(t.title)
  if (t.title !== prevTitle) {
    setPrevTitle(t.title)
    setTitle(t.title)
  }
  const off = !t.selected

  return (
    <li className={`space-y-2 px-4 py-3 ${off ? 'bg-slate-50/70' : ''}`}>
      <div className="flex items-start gap-2.5">
        <input
          type="checkbox"
          checked={t.selected}
          disabled={busy}
          onChange={(e) => onSave({ selected: e.target.checked })}
          className="mt-2 h-4 w-4 shrink-0 accent-brand-600"
          title={t.selected ? 'Bỏ tick: không đưa việc này lên bảng' : 'Tick: đưa việc này lên bảng'}
        />
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <input
              value={title}
              disabled={busy}
              onChange={(e) => setTitle(e.target.value)}
              onBlur={() => {
                const trimmed = title.trim()
                if (!trimmed) setTitle(t.title)
                else if (trimmed !== t.title) onSave({ title: trimmed })
              }}
              onKeyDown={(e) => e.key === 'Enter' && (e.currentTarget as HTMLInputElement).blur()}
              maxLength={255}
              className={`min-w-0 flex-1 rounded-lg border border-transparent px-1.5 py-1 text-sm font-medium outline-none hover:border-slate-200 focus:border-brand-400 disabled:cursor-not-allowed disabled:opacity-60 ${off ? 'text-slate-400 line-through' : 'text-slate-900'}`}
            />
            {t.duplicate_of_task_id && (
              <span className={`${chip} bg-sky-100 text-sky-800`} title="Lần tóm tắt trước đã đẩy một việc giống hệt lên bảng">
                đã có trên bảng
                {dupBoardId && (
                  <Link to={`/boards/${dupBoardId}?task=${t.duplicate_of_task_id}`} className="ml-1 underline">
                    xem
                  </Link>
                )}
              </span>
            )}
            {t.status === 'rejected' && !t.selected && <span className={`${chip} bg-slate-200 text-slate-600`}>đã bỏ</span>}
          </div>

          <div className={`grid gap-3 sm:grid-cols-[1.4fr_1fr_0.8fr] ${off ? 'opacity-60' : ''}`}>
            <div>
              <p className="mb-1 text-xs text-slate-400">Ai làm</p>
              <AssigneePicker
                members={members}
                assigneeId={t.assignee?.id ?? null}
                assigneeName={t.assignee_name}
                disabled={busy}
                onChange={(v) => onSave(v)}
              />
              <AiHint t={t} />
            </div>
            <div>
              <p className="mb-1 text-xs text-slate-400">Hạn chót</p>
              <input
                type="date"
                value={t.due_date ?? ''}
                disabled={busy}
                onChange={(e) => onSave({ due_date: e.target.value || null })}
                className={`${field} w-full ${t.due_approximate ? 'border-amber-300 bg-amber-50' : ''}`}
              />
              <div className="mt-1 flex flex-wrap items-center gap-1 text-[11px] text-slate-500">
                {t.due_text && <span>AI nghe “{t.due_text}”</span>}
                {t.due_approximate && <ApproxChip />}
                {t.due_text && !t.due_date && <span className="text-amber-700">chưa đổi được sang ngày</span>}
              </div>
            </div>
            <div>
              <p className="mb-1 text-xs text-slate-400">Ưu tiên</p>
              <select
                value={t.priority}
                disabled={busy}
                onChange={(e) => onSave({ priority: e.target.value as Priority })}
                className={`${field} w-full`}
              >
                {(Object.keys(PRIORITY) as Priority[]).map((p) => (
                  <option key={p} value={p}>
                    {PRIORITY[p].label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <Evidence t={t} onPlay={onPlay} />
        </div>
      </div>
    </li>
  )
}

/** Một đầu việc ở chế độ CHỈ XEM (người không có quyền duyệt). */
function DraftReadOnly({ t, onPlay }: { t: ExtractedTask; onPlay: ((sec: number) => void) | null }) {
  return (
    <li className={`space-y-2 px-4 py-3 ${t.status === 'rejected' ? 'opacity-60' : ''}`}>
      <div className="flex items-start gap-2">
        <p className="min-w-0 flex-1 text-sm font-medium text-slate-900">{t.title}</p>
        {t.status === 'rejected' && <span className={`${chip} bg-slate-200 text-slate-600`}>đã bỏ</span>}
        <span className={`shrink-0 ${chip} ${PRIORITY[t.priority].className}`}>{PRIORITY[t.priority].label}</span>
      </div>
      <dl className="grid gap-x-6 gap-y-1.5 text-sm sm:grid-cols-2">
        <div className="flex items-center gap-2">
          <dt className="shrink-0 text-xs text-slate-400">Ai làm</dt>
          <dd className="min-w-0">
            <Assignee t={t} />
          </dd>
        </div>
        <div className="flex items-center gap-2">
          <dt className="shrink-0 text-xs text-slate-400">Hạn</dt>
          <dd className="min-w-0">
            <DueView t={t} />
          </dd>
        </div>
      </dl>
      <Evidence t={t} onPlay={onPlay} />
    </li>
  )
}

function applyOptimisticDraft(task: ExtractedTask, body: DraftInput, members: User[]): ExtractedTask {
  const next: ExtractedTask = { ...task }
  if (body.selected !== undefined) {
    next.selected = body.selected
    if (body.selected && task.status === 'rejected') next.status = 'pending'
  }
  if (body.title !== undefined) next.title = body.title
  if (body.due_date !== undefined) {
    next.due_date = body.due_date
    next.due_approximate = false
  }
  if (body.priority !== undefined) next.priority = body.priority
  if (body.assignee_id !== undefined || body.assignee_name !== undefined) {
    if (body.assignee_id != null) {
      next.assignee = members.find((m) => m.id === body.assignee_id) ?? next.assignee
      next.assignee_name = null
      next.assignee_match = 'manual'
    } else if (body.assignee_name) {
      next.assignee = null
      next.assignee_name = body.assignee_name
      next.assignee_match = 'manual'
    } else {
      next.assignee = null
      next.assignee_name = null
      next.assignee_match = 'none'
    }
  }
  return next
}

/**
 * F14–F17: đầu việc AI tách từ cuộc họp.
 * - Trưởng nhóm / người tải cuộc họp lên: DUYỆT (tick, sửa) rồi "Đẩy lên bảng".
 * - Thành viên khác: chỉ xem.
 * Việc đã đẩy được giữ ở mục "Đã lên bảng" (truy vết, F18).
 */
export default function ExtractedTasksView({
  meeting,
  members,
  boards,
  inviteCode,
  audioRef,
  onChange,
}: {
  meeting: MeetingDetail
  members: User[]
  boards: BoardBrief[]
  /** Mã mời của nhóm — link trong tin nhắn dán Zalo (F22) */
  inviteCode?: string
  audioRef: RefObject<HTMLAudioElement | null>
  onChange: (d: MeetingDetail) => void
}) {
  const qc = useQueryClient()
  const tasks = meeting.extracted_tasks
  const canReview = meeting.can_review

  const todo = useMemo(
    () => [...tasks.filter((t) => t.status === 'pending'), ...tasks.filter((t) => t.status === 'rejected')],
    [tasks],
  )
  const pushed = tasks.filter((t) => t.status === 'accepted')
  const chosen = todo.filter((t) => t.selected)
  // Bảng chứa thẻ đã đẩy (để link "đã có trên bảng → xem")
  const boardOfTask = new Map(pushed.filter((t) => t.task_id).map((t) => [t.task_id!, t.task_board_id]))

  const [boardId, setBoardId] = useState<number | null>(null)
  const targetBoard =
    boardId !== null && boards.some((b) => b.id === boardId) ? boardId : (boards[0]?.id ?? null)
  const [pushedMsg, setPushedMsg] = useState<{ n: number; board: BoardBrief | null } | null>(null)
  const [pendingSaves, setPendingSaves] = useState(0)
  const [saveError, setSaveError] = useState<unknown>(null)
  const [syncError, setSyncError] = useState<unknown>(null)
  const [retryingSync, setRetryingSync] = useState(false)

  const mountedRef = useRef(true)
  const meetingIdRef = useRef(meeting.id)
  const membersRef = useRef(members)
  const onChangeRef = useRef(onChange)
  const saveQueueRef = useRef<Promise<void>>(Promise.resolve())
  const draftSeqRef = useRef<Map<number, number>>(new Map())
  // Lưu bản gốc đã được máy chủ xác nhận trước khi áp dụng chỉnh sửa lạc quan cho từng dòng
  const draftBaselineRef = useRef<Map<number, ExtractedTask>>(new Map())
  const pendingEditsRef = useRef<Map<number, { seq: number; body: DraftInput }[]>>(new Map())
  const syncErrorRef = useRef<unknown>(null)
  const saveFailureCountRef = useRef(0)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])
  useEffect(() => {
    meetingIdRef.current = meeting.id
  }, [meeting.id])
  useEffect(() => {
    membersRef.current = members
  }, [members])
  useEffect(() => {
    onChangeRef.current = onChange
  }, [onChange])

  const removePendingEdit = (draftId: number, seq: number) => {
    const list = pendingEditsRef.current.get(draftId)
    if (!list) return
    const next = list.filter((item) => item.seq !== seq)
    if (next.length > 0) pendingEditsRef.current.set(draftId, next)
    else pendingEditsRef.current.delete(draftId)
  }

  // Tải lại trực tiếp trạng thái thật từ máy chủ (không dùng refetchQueries mặc định vốn tự tạm dừng khi offline
  // và có thể ghi đè state error của MeetingPage). Giữ nguyên các sửa đổi mới hơn đang xếp hàng của các dòng khác.
  const resyncMeetingFromServer = async (meetingId: number) => {
    await qc.cancelQueries({ queryKey: ['meeting', meetingId], exact: true })
    const fresh = await getMeeting(meetingId)
    if (!mountedRef.current || meetingIdRef.current !== meetingId) return
    let merged = fresh
    if (pendingEditsRef.current.size > 0) {
      merged = {
        ...fresh,
        extracted_tasks: fresh.extracted_tasks.map((serverTask) => {
          const edits = pendingEditsRef.current.get(serverTask.id)
          if (!edits || edits.length === 0) return serverTask
          draftBaselineRef.current.set(serverTask.id, serverTask)
          return edits.reduce((acc, item) => applyOptimisticDraft(acc, item.body, membersRef.current), serverTask)
        }),
      }
    }
    syncErrorRef.current = null
    setSyncError(null)
    onChangeRef.current(merged)
  }

  const retrySync = () => {
    if (retryingSync) return
    const meetingId = meetingIdRef.current
    setRetryingSync(true)
    setPendingSaves((n) => n + 1)
    saveQueueRef.current = saveQueueRef.current.then(async () => {
      try {
        if (!mountedRef.current || meetingIdRef.current !== meetingId) return
        await resyncMeetingFromServer(meetingId)
        if (!mountedRef.current || meetingIdRef.current !== meetingId) return
        setSaveError(null)
        push.reset()
      } catch (err) {
        if (!mountedRef.current || meetingIdRef.current !== meetingId) return
        syncErrorRef.current = err
        setSyncError(err)
      } finally {
        if (mountedRef.current && meetingIdRef.current === meetingId) {
          setRetryingSync(false)
          setPendingSaves((n) => Math.max(0, n - 1))
        }
      }
    })
  }

  const push = useMutation({
    mutationFn: async ({ boardId: bid }: { boardId: number; board: BoardBrief | null }) => {
      const meetingId = meetingIdRef.current
      const failsBefore = saveFailureCountRef.current
      await saveQueueRef.current
      if (syncErrorRef.current) {
        throw new Error('Dữ liệu đầu việc chưa đồng bộ với máy chủ. Hãy bấm “Tải lại” trước khi đẩy lên bảng.')
      }
      if (saveFailureCountRef.current !== failsBefore) {
        throw new Error('Có thay đổi chưa lưu được nên chưa đẩy lên bảng. Hãy kiểm tra lại danh sách đầu việc.')
      }
      const before = qc.getQueryData<MeetingDetail>(['meeting', meetingId]) ?? meeting
      const prevAcceptedIds = new Set(before.extracted_tasks.filter((t) => t.status === 'accepted').map((t) => t.id))
      const detail = await pushToBoard(meetingId, bid)
      const pushedCount = detail.extracted_tasks.filter(
        (t) => t.status === 'accepted' && !prevAcceptedIds.has(t.id) && (t.task_board_id == null || t.task_board_id === bid),
      ).length
      return { detail, pushedCount }
    },
    onMutate: () => setSaveError(null),
    onSuccess: ({ detail, pushedCount }, vars) => {
      onChangeRef.current(detail)
      const board = boards.find((b) => b.id === vars.boardId) ?? vars.board
      setPushedMsg({ n: pushedCount, board })
      qc.invalidateQueries({ queryKey: ['board', vars.boardId] })
      qc.invalidateQueries({ queryKey: ['pending-names', meeting.workspace_id] })
      qc.invalidateQueries({ queryKey: ['my-tasks'] })
    },
  })

  const saveDraft = (id: number, body: DraftInput) => {
    const meetingId = meeting.id
    const seq = (draftSeqRef.current.get(id) ?? 0) + 1
    draftSeqRef.current.set(id, seq)

    // Chụp bản gốc trước khi cập nhật lạc quan để hoàn tác đúng dòng lỗi mà không đè các dòng khác
    const curCache = qc.getQueryData<MeetingDetail>(['meeting', meetingId])
    const currentRow =
      curCache?.extracted_tasks.find((task) => task.id === id) ?? meeting.extracted_tasks.find((task) => task.id === id)
    if (currentRow && !draftBaselineRef.current.has(id)) {
      draftBaselineRef.current.set(id, currentRow)
    }
    const existingEdits = pendingEditsRef.current.get(id) ?? []
    pendingEditsRef.current.set(id, [...existingEdits, { seq, body }])

    setSaveError(null)
    push.reset()
    setPendingSaves((n) => n + 1)

    // Cập nhật lạc quan đúng dòng vừa sửa để tick/sửa nhanh nhiều dòng không bị phản hồi cũ đè ngược
    qc.setQueryData<MeetingDetail>(['meeting', meetingId], (cur) =>
      cur
        ? {
            ...cur,
            extracted_tasks: cur.extracted_tasks.map((task) =>
              task.id === id ? applyOptimisticDraft(task, body, membersRef.current) : task,
            ),
          }
        : cur,
    )

    // Xếp hàng tuần tự để backend xử lý đúng thứ tự thao tác và chỉ gộp đúng dòng vừa lưu
    saveQueueRef.current = saveQueueRef.current.then(async () => {
      try {
        const d = await updateDraft(id, body)
        if (!mountedRef.current || meetingIdRef.current !== meetingId) return
        removePendingEdit(id, seq)
        const updatedRow = d.extracted_tasks.find((x) => x.id === id)
        if (updatedRow) {
          if ((pendingEditsRef.current.get(id)?.length ?? 0) > 0) {
            draftBaselineRef.current.set(id, updatedRow)
          } else {
            draftBaselineRef.current.delete(id)
          }
        }
        if (draftSeqRef.current.get(id) !== seq) return
        if (syncErrorRef.current && pendingEditsRef.current.size === 0) {
          syncErrorRef.current = null
          setSyncError(null)
          onChangeRef.current(d)
          return
        }
        const cur = qc.getQueryData<MeetingDetail>(['meeting', meetingId])
        if (cur && updatedRow) {
          onChangeRef.current({
            ...cur,
            extracted_tasks: cur.extracted_tasks.map((x) => (x.id === id ? updatedRow : x)),
          })
        } else {
          onChangeRef.current(d)
        }
      } catch (err) {
        if (!mountedRef.current || meetingIdRef.current !== meetingId) return
        saveFailureCountRef.current += 1
        removePendingEdit(id, seq)
        setSaveError(err)

        // Hoàn tác ngay đúng dòng vừa lỗi nếu không bị sửa đổi mới hơn của cùng dòng đó ghi đè
        const baselineRow = draftBaselineRef.current.get(id)
        if (baselineRow && draftSeqRef.current.get(id) === seq) {
          qc.setQueryData<MeetingDetail>(['meeting', meetingId], (cur) =>
            cur
              ? {
                  ...cur,
                  extracted_tasks: cur.extracted_tasks.map((task) => (task.id === id ? baselineRow : task)),
                }
              : cur,
          )
        }
        if ((pendingEditsRef.current.get(id)?.length ?? 0) === 0) {
          draftBaselineRef.current.delete(id)
        }

        // Giữ pendingSaves > 0 trong lúc đồng bộ lại với máy chủ; nếu vẫn lỗi thì khóa nút Đẩy cho đến khi Tải lại thành công
        try {
          await resyncMeetingFromServer(meetingId)
        } catch (syncErr) {
          if (!mountedRef.current || meetingIdRef.current !== meetingId) return
          syncErrorRef.current = syncErr
          setSyncError(syncErr)
        }
      } finally {
        if (mountedRef.current && meetingIdRef.current === meetingId) {
          setPendingSaves((n) => Math.max(0, n - 1))
        }
      }
    })
  }

  const busy = meeting.status === 'summarizing' || push.isPending || retryingSync

  const play =
    meeting.has_audio && audioRef
      ? (t: number) => {
          const audio = audioRef.current
          if (!audio) return
          audio.currentTime = t
          void audio.play()
        }
      : null

  const warn = {
    noOne: chosen.filter((t) => !t.assignee && !t.assignee_name).length,
    approx: chosen.filter((t) => t.due_approximate).length,
    noEvidence: chosen.filter((t) => t.evidence_quote && !t.evidence_found).length,
  }

  return (
    <SpeakersKnown.Provider value={meeting.source_type === 'online'}>
    <div className="glass rounded-2xl border">
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 px-4 py-3">
        <h2 className="font-semibold">{canReview ? 'Duyệt đầu việc' : 'Đầu việc AI đề xuất'}</h2>
        <span className="text-xs text-slate-500">
          {todo.length} chờ duyệt{pushed.length > 0 && ` · ${pushed.length} đã lên bảng`}
        </span>
        <span className="ml-auto rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">
          {canReview ? 'Sửa, bỏ tick việc AI hiểu sai, rồi đẩy lên bảng' : 'Chỉ xem'}
        </span>
      </div>

      {pushedMsg && (
        <p className="border-b border-emerald-100 bg-emerald-50 px-4 py-2 text-sm text-emerald-800">
          <CircleCheck className="mr-1 inline size-4 align-[-3px]" aria-hidden="true" />
          {pushedMsg.board ? (
            <>
              Đã đẩy {pushedMsg.n} việc lên bảng “{pushedMsg.board.name}”.{' '}
              <Link to={`/boards/${pushedMsg.board.id}`} className="font-medium underline">
                Mở bảng <ArrowRight className="inline size-3.5 align-[-2px]" aria-hidden="true" />
              </Link>
            </>
          ) : (
            <>Đã đẩy {pushedMsg.n} việc lên bảng.</>
          )}
        </p>
      )}

      {todo.length === 0 ? (
        <p className="px-4 py-6 text-center text-sm text-slate-500">
          {pushed.length ? 'Không còn đầu việc nào chờ duyệt.' : 'AI không tìm thấy việc nào được giao trong cuộc họp này.'}
        </p>
      ) : (
        <ul className="divide-y divide-slate-100">
          {todo.map((t) =>
            canReview ? (
              <DraftEditor
                key={t.id}
                t={t}
                members={members}
                dupBoardId={t.duplicate_of_task_id ? (boardOfTask.get(t.duplicate_of_task_id) ?? null) : null}
                busy={busy}
                onSave={(body) => saveDraft(t.id, body)}
                onPlay={play}
              />
            ) : (
              <DraftReadOnly key={t.id} t={t} onPlay={play} />
            ),
          )}
        </ul>
      )}

      {canReview && todo.length > 0 && (
        <div className="space-y-2 border-t border-slate-100 bg-slate-50/60 px-4 py-3">
          {(warn.noOne > 0 || warn.approx > 0 || warn.noEvidence > 0) && (
            <p className="text-xs text-amber-700">
              Lưu ý trong các việc được chọn:
              {warn.noOne > 0 && ` ${warn.noOne} việc chưa có người làm (thẻ sẽ để trống người làm);`}
              {warn.approx > 0 && ` ${warn.approx} hạn chót là ước lượng;`}
              {warn.noEvidence > 0 && ` ${warn.noEvidence} việc không thấy câu gốc trong bản ghi;`}
            </p>
          )}
          {syncError !== null && (
            <div
              role="alert"
              className="flex flex-wrap items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700"
            >
              <TriangleAlert className="size-4 shrink-0" aria-hidden="true" />
              <p className="min-w-0 flex-1">
                Không thể đồng bộ danh sách đầu việc với máy chủ ({errorMessage(syncError, 'mất kết nối')}). Hãy bấm{' '}
                <b>Tải lại</b> trước khi đẩy lên bảng.
              </p>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                loading={retryingSync}
                disabled={pendingSaves > 0 && !retryingSync}
                onClick={retrySync}
              >
                <RotateCw aria-hidden="true" /> Tải lại
              </Button>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <label className="text-sm text-slate-600" htmlFor="push-board">
              Đẩy vào bảng
            </label>
            <select
              id="push-board"
              value={targetBoard ?? ''}
              disabled={busy || boards.length === 0}
              onChange={(e) => setBoardId(e.target.value ? Number(e.target.value) : null)}
              className={field}
            >
              {boards.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </select>
            <span className="text-xs text-slate-500">(cột đầu tiên)</span>
            {/* Trước đây nút "Đẩy lên bảng" bị khóa mà không nói vì sao */}
            {boards.length === 0 && (
              <p className="w-full text-xs text-amber-700">
                Nhóm chưa có bảng công việc nào nên chưa đẩy được.{' '}
                <Link to={`/workspaces/${meeting.workspace_id}`} className="font-medium text-brand-600 hover:underline">
                  Tạo bảng ở trang nhóm
                </Link>{' '}
                rồi quay lại đây.
              </p>
            )}
            <Button
              className="ml-auto"
              disabled={busy || pendingSaves > 0 || syncError !== null || chosen.length === 0 || !targetBoard}
              onClick={() => {
                if (targetBoard == null) return
                const b = boards.find((x) => x.id === targetBoard) ?? null
                const skipped = todo.length - chosen.length
                const msg =
                  `Đẩy ${chosen.length} việc lên bảng${b ? ` “${b.name}”` : ''}?` +
                  (skipped ? `\n${skipped} việc bỏ tick sẽ được đánh dấu “đã bỏ” (vẫn đẩy lại được sau).` : '')
                if (confirm(msg)) push.mutate({ boardId: targetBoard, board: b })
              }}
            >
              <Upload aria-hidden="true" /> Đẩy {chosen.length} việc lên bảng
            </Button>
          </div>
          <ErrorText>
            {push.error ? errorMessage(push.error) : !syncError && saveError ? errorMessage(saveError) : null}
          </ErrorText>
        </div>
      )}

      {pushed.length > 0 && (
        <details className="border-t border-slate-100" open={todo.length === 0}>
          <summary className="cursor-pointer px-4 py-2.5 text-sm font-medium text-slate-700">
            <CircleCheck className="mr-1 inline size-4 align-[-3px] text-emerald-600" aria-hidden="true" />
            Đã lên bảng ({pushed.length})
          </summary>
          <ul className="divide-y divide-slate-100 border-t border-slate-100">
            {pushed.map((t) => (
              <li key={t.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2 text-sm">
                <span className="min-w-0 flex-1 text-slate-800">{t.title}</span>
                <span className="text-xs text-slate-500">
                  {t.assignee?.full_name ?? t.assignee_name ?? 'chưa có người làm'}
                  {t.due_date && ` · ${formatDate(t.due_date)}`}
                </span>
                {t.task_id && t.task_board_id ? (
                  <Link to={`/boards/${t.task_board_id}?task=${t.task_id}`} className="text-xs text-brand-600 hover:underline">
                    Mở thẻ
                  </Link>
                ) : (
                  <span className="text-xs text-slate-400">thẻ đã bị xóa khỏi bảng</span>
                )}
              </li>
            ))}
          </ul>
          {canReview && <ShareMessageBox meeting={meeting} pushed={pushed} inviteCode={inviteCode} />}
        </details>
      )}
    </div>
    </SpeakersKnown.Provider>
  )
}

/** F22 — Tin nhắn soạn sẵn (ai – việc – hạn + link) để trưởng nhóm dán vào Zalo / Messenger. */
function ShareMessageBox({
  meeting,
  pushed,
  inviteCode,
}: {
  meeting: MeetingDetail
  pushed: ExtractedTask[]
  inviteCode?: string
}) {
  const [copied, setCopied] = useState(false)
  // Link mời của nhóm: thành viên bấm vào là mở nhóm; người chưa có tài khoản đăng ký xong là vào nhóm luôn
  const link = inviteCode ? `${window.location.origin}/join/${inviteCode}` : `${window.location.origin}/meetings/${meeting.id}`
  const message = buildShareMessage(meeting, pushed, link)
  useEffect(() => {
    if (!copied) return
    const t = window.setTimeout(() => setCopied(false), 2500)
    return () => window.clearTimeout(t)
  }, [copied])
  return (
    <div className="border-t border-slate-100 px-4 py-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-medium text-slate-700">Tin nhắn để dán vào Zalo / Messenger</p>
        <Button size="sm" variant="secondary" onClick={async () => setCopied(await copyText(message))}>
          {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
          {copied ? 'Đã sao chép' : 'Sao chép'}
        </Button>
      </div>
      <pre className="max-h-64 overflow-auto rounded-xl bg-slate-50 px-3 py-2 font-sans text-xs whitespace-pre-wrap text-slate-700">
        {message}
      </pre>
    </div>
  )
}
