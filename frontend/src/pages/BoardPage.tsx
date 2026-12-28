import { useCallback, useMemo, useState } from 'react'
import { Search } from 'lucide-react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createColumn, deleteBoard, getBoard, renameBoard } from '../api/endpoints'
import type { Priority, Task } from '../api/types'
import KanbanBoard from '../components/board/KanbanBoard'
import TaskModal from '../components/board/TaskModal'
import { ErrorText, FIELD, PageNotice, Spinner } from '../components/ui'
import { useBoardSocket } from '../hooks/useBoardSocket'
import { dueState, errorMessage, isNotFound, PRIORITY, retryUnlessNotFound } from '../lib/utils'
import { NO_LONGER_MEMBER_TEXT, useLostAccess } from '../stores/access'
import { useAuth } from '../stores/auth'

type Filters = { q: string; assignee: string; priority: '' | Priority; due: '' | 'overdue' | 'soon' | 'none' }
const EMPTY: Filters = { q: '', assignee: '', priority: '', due: '' }

const selectCls = `${FIELD} !px-2 !py-1.5`

export default function BoardPage() {
  const id = Number(useParams().id)
  const me = useAuth((s) => s.user)!
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const openTaskId = params.get('task') ? Number(params.get('task')) : null

  const { data: board, isLoading, error } = useQuery({
    queryKey: ['board', id],
    queryFn: () => getBoard(id),
    retry: retryUnlessNotFound,
  })
  const connected = useBoardSocket(id)
  // Máy chủ vừa cắt kết nối realtime của bảng này (mình bị xóa khỏi nhóm / tự rời nhóm ở tab khác)
  const lostAccess = useLostAccess(`boards/${id}`)
  const [filters, setFilters] = useState<Filters>(EMPTY)

  const openTask = useCallback((taskId: number) => setParams({ task: String(taskId) }), [setParams])
  const closeTask = useCallback(() => setParams({}), [setParams])

  const refresh = () => qc.invalidateQueries({ queryKey: ['board', id] })
  const [boardError, setBoardError] = useState<{ boardId: number; msg: string } | null>(null)
  const actionError = boardError?.boardId === id ? boardError.msg : null
  const onActionError = (e: unknown) => setBoardError({ boardId: id, msg: errorMessage(e) })

  const addColumn = useMutation({
    mutationFn: (name: string) => createColumn(id, name),
    onMutate: () => setBoardError(null),
    onSuccess: refresh,
    onError: onActionError,
  })
  const rename = useMutation({
    mutationFn: (name: string) => renameBoard(id, name),
    onMutate: () => setBoardError(null),
    onSuccess: refresh,
    onError: onActionError,
  })
  const remove = useMutation({
    mutationFn: () => deleteBoard(id),
    onMutate: () => setBoardError(null),
    onSuccess: () => navigate(board ? `/workspaces/${board.workspace_id}` : '/'),
    onError: onActionError,
  })

  const doneColumnIds = useMemo(
    () => new Set((board?.columns ?? []).filter((c) => c.is_done).map((c) => c.id)),
    [board?.columns],
  )

  // Lọc thẻ (F07). null = không lọc → cho phép kéo-thả
  const filterFn = useMemo(() => {
    const q = filters.q.trim().toLowerCase()
    const active = q || filters.assignee || filters.priority || filters.due
    if (!active) return null
    return (t: Task) => {
      if (q && !t.title.toLowerCase().includes(q) && !(t.description ?? '').toLowerCase().includes(q)) return false
      if (filters.assignee === 'me' && t.assignee?.id !== me.id) return false
      if (filters.assignee === 'none' && (t.assignee || t.assignee_name)) return false
      if (/^\d+$/.test(filters.assignee) && t.assignee?.id !== Number(filters.assignee)) return false
      if (filters.priority && t.priority !== filters.priority) return false
      const isDone = doneColumnIds.has(t.column_id)
      const ds = dueState(t.due_date)
      if (filters.due === 'overdue' && (isDone || ds !== 'overdue')) return false
      if (filters.due === 'soon' && (isDone || (ds !== 'today' && ds !== 'soon'))) return false
      if (filters.due === 'none' && t.due_date) return false
      return true
    }
  }, [filters, me.id, doneColumnIds])

  if (isLoading) return <Spinner />
  if (lostAccess && isNotFound(error)) return <PageNotice>{NO_LONGER_MEMBER_TEXT}</PageNotice>
  if (error || !board) return <p className="p-8 text-center text-rose-600">{errorMessage(error, 'Không tìm thấy bảng')}</p>

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* Thanh tiêu đề + bộ lọc */}
      <div className="border-b border-slate-200 glass px-4 py-3">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <Link to={`/workspaces/${board.workspace_id}`} className="text-sm text-slate-500 hover:underline">
            {board.workspace_name}
          </Link>
          <span className="text-slate-300">/</span>
          <h1 className="text-lg font-bold">{board.name}</h1>
          <span
            title={connected ? 'Đang cập nhật theo thời gian thực' : 'Mất kết nối realtime — đang thử lại'}
            className={`flex items-center gap-1 text-xs ${connected ? 'text-emerald-600' : 'text-slate-400'}`}
          >
            <span className={`h-2 w-2 rounded-full ${connected ? 'bg-emerald-500' : 'bg-slate-300'}`} />
            {connected ? 'Trực tuyến' : 'Ngoại tuyến'}
          </span>
          <div className="ml-auto flex gap-1">
            <button
              className="rounded-lg px-2 py-1 text-sm text-slate-600 hover:bg-slate-100 disabled:opacity-50"
              disabled={rename.isPending}
              onClick={() => {
                const name = prompt('Tên bảng', board.name)
                if (name?.trim()) rename.mutate(name.trim())
              }}
            >
              Đổi tên
            </button>
            {/* Chỉ trưởng nhóm được xóa bảng (backend cũng chặn) → thành viên không thấy nút để khỏi bấm rồi bị lỗi 403 */}
            {me.id === board.owner_id && (
              <button
                className="rounded-lg px-2 py-1 text-sm text-rose-600 hover:bg-rose-50 disabled:opacity-50"
                disabled={remove.isPending}
                onClick={() => confirm(`Xóa bảng “${board.name}” và toàn bộ thẻ?`) && remove.mutate()}
              >
                Xóa bảng
              </button>
            )}
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-2">
          <label className="relative">
            <span className="sr-only">Tìm công việc</span>
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-slate-400" aria-hidden="true" />
            <input
              value={filters.q}
              onChange={(e) => setFilters({ ...filters, q: e.target.value })}
              placeholder="Tìm công việc…"
              className={`w-52 ${FIELD} !py-1.5 !pl-8`}
            />
          </label>
          <select className={selectCls} value={filters.assignee} onChange={(e) => setFilters({ ...filters, assignee: e.target.value })}>
            <option value="">Mọi người</option>
            <option value="me">Việc của tôi</option>
            <option value="none">Chưa giao</option>
            {board.members.map((m) => (
              <option key={m.id} value={m.id}>
                {m.full_name}
              </option>
            ))}
          </select>
          <select
            className={selectCls}
            value={filters.priority}
            onChange={(e) => setFilters({ ...filters, priority: e.target.value as Filters['priority'] })}
          >
            <option value="">Mọi mức ưu tiên</option>
            {(Object.keys(PRIORITY) as Priority[]).map((p) => (
              <option key={p} value={p}>
                Ưu tiên {PRIORITY[p].label.toLowerCase()}
              </option>
            ))}
          </select>
          <select className={selectCls} value={filters.due} onChange={(e) => setFilters({ ...filters, due: e.target.value as Filters['due'] })}>
            <option value="">Mọi hạn chót</option>
            <option value="overdue">Quá hạn</option>
            <option value="soon">Sắp đến hạn (≤ 2 ngày)</option>
            <option value="none">Không có hạn</option>
          </select>
          {filterFn && (
            <>
              <button className="text-sm text-brand-600 hover:underline" onClick={() => setFilters(EMPTY)}>
                Xóa bộ lọc
              </button>
              <span className="text-xs text-slate-500">(Tắt kéo-thả khi đang lọc)</span>
            </>
          )}
        </div>
        {actionError && (
          <div className="mt-2">
            <ErrorText>{actionError}</ErrorText>
          </div>
        )}
      </div>

      {/* Vùng bảng: cuộn ngang khi nhiều cột */}
      <div className="flex min-h-0 flex-1 overflow-x-auto p-4">
        {/* Khối này tự giãn cao hết vùng bảng → "làn" của mỗi cột cao hết màn hình, thả thẻ vào khoảng trống
            bên dưới một cột ngắn vẫn trúng cột đó */}
        <div className="flex items-start gap-3">
          <KanbanBoard board={board} filterFn={filterFn} onOpenTask={openTask} />
          <button
            className="w-64 shrink-0 rounded-xl border-2 border-dashed border-slate-300 px-3 py-3 text-left text-sm text-slate-500 hover:border-brand-300 hover:text-brand-600 disabled:opacity-50"
            disabled={addColumn.isPending}
            onClick={() => {
              const name = prompt('Tên cột mới')
              if (name?.trim()) addColumn.mutate(name.trim())
            }}
          >
            + Thêm cột
          </button>
        </div>
      </div>

      {openTaskId && <TaskModal key={openTaskId} taskId={openTaskId} board={board} onClose={closeTask} />}
    </div>
  )
}
