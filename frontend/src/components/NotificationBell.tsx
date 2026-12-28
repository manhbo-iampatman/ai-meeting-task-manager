import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { Bell, Check, CircleCheck, Clock, Hand, TriangleAlert, Undo2, UserCheck, UserPlus, X, type LucideIcon } from 'lucide-react'
import { acceptInvite, declineInvite, listNotifications, markAllRead, markNotificationRead, undoClaim } from '../api/endpoints'
import type { Notification } from '../api/types'
import { errorMessage, formatDate, timeAgo } from '../lib/utils'

function count(p: Notification['payload']): string {
  const parts = []
  if (p.task_count) parts.push(`${p.task_count} việc trên bảng`)
  if (p.draft_count) parts.push(`${p.draft_count} đầu việc nháp`)
  return parts.join(' và ') || 'các việc'
}

function text(n: Notification): string {
  const p = n.payload
  if (n.type === 'workspace_invite') return `${p.inviter_name ?? 'Trưởng nhóm'} mời bạn tham gia nhóm “${p.workspace_name}”`
  if (n.type === 'invite_accepted') return `${p.actor_name ?? 'Thành viên'} đã chấp nhận lời mời vào nhóm “${p.workspace_name}”`
  if (n.type === 'task_assigned') return `${p.actor_name ?? 'Ai đó'} giao cho bạn: “${p.task_title}”`
  if (n.type === 'task_completed') return `${p.actor_name ?? 'Ai đó'} đã hoàn thành: “${p.task_title}”`
  if (n.type === 'task_overdue') return `Quá hạn (${formatDate(p.due_date ?? null)}): “${p.task_title}”`
  if (n.type === 'name_claimed') return `Bạn đã nhận tên “${p.name}”: ${count(p)} giờ là của bạn`
  if (n.type === 'name_claimed_member') return `${p.claimer_name} đã nhận tên “${p.name}” (${count(p)})`
  if (n.type === 'name_claim_undone') return `${p.actor_name} đã hoàn tác việc bạn nhận tên “${p.name}”`
  return `Sắp đến hạn (${formatDate(p.due_date ?? null)}): “${p.task_title}”`
}

// Mỗi loại thông báo một biểu tượng + màu: nhìn lướt là biết việc gì
const ICON: Record<Notification['type'], { icon: LucideIcon; tone: string }> = {
  workspace_invite: { icon: UserPlus, tone: 'bg-brand-100 text-brand-700' },
  invite_accepted: { icon: UserCheck, tone: 'bg-emerald-100 text-emerald-700' },
  task_assigned: { icon: UserPlus, tone: 'bg-brand-100 text-brand-700' },
  task_completed: { icon: CircleCheck, tone: 'bg-emerald-100 text-emerald-700' },
  task_due_soon: { icon: Clock, tone: 'bg-amber-100 text-amber-700' },
  task_overdue: { icon: TriangleAlert, tone: 'bg-rose-100 text-rose-700' },
  name_claimed: { icon: Hand, tone: 'bg-emerald-100 text-emerald-700' },
  name_claimed_member: { icon: Hand, tone: 'bg-emerald-100 text-emerald-700' },
  name_claim_undone: { icon: Undo2, tone: 'bg-slate-100 text-slate-600' },
}

function TypeIcon({ type }: { type: Notification['type'] }) {
  const { icon: Icon, tone } = ICON[type] ?? { icon: Bell, tone: 'bg-slate-100 text-slate-600' }
  return (
    <span className={`flex size-8 shrink-0 items-center justify-center rounded-full ${tone}`}>
      <Icon className="size-4" aria-hidden="true" />
    </span>
  )
}

/** Bấm vào thông báo thì đi đâu */
function target(n: Notification): string | null {
  const p = n.payload
  if (n.type === 'workspace_invite') {
    return p.status === 'accepted' ? `/workspaces/${p.workspace_id}` : null
  }
  if (n.type === 'invite_accepted') return `/workspaces/${p.workspace_id}`
  if (n.type === 'name_claimed') return '/my-tasks'
  if (n.type === 'name_claimed_member' || n.type === 'name_claim_undone') return `/workspaces/${p.workspace_id}`
  return `/boards/${p.board_id}?task=${p.task_id}`
}

export default function NotificationBell() {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const qc = useQueryClient()
  const navigate = useNavigate()

  // Hỏi server mỗi 10 giây để lời mời mới hiện nhanh
  const { data } = useQuery({ queryKey: ['notifications'], queryFn: listNotifications, refetchInterval: 10000 })
  const readOne = useMutation({
    mutationFn: markNotificationRead,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })
  const readAll = useMutation({
    mutationFn: markAllRead,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })
  // F21: trưởng nhóm hoàn tác một lần nhận tên (nhận nhầm / nhận bậy)
  const undo = useMutation({
    mutationFn: undoClaim,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['notifications'] })
      qc.invalidateQueries({ queryKey: ['pending-names'] })
      qc.invalidateQueries({ queryKey: ['board'] })
      qc.invalidateQueries({ queryKey: ['workspace'] })
    },
    onError: (e) => alert(errorMessage(e)),
  })
  const accept = useMutation({
    mutationFn: acceptInvite,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['notifications'] })
      qc.invalidateQueries({ queryKey: ['workspaces'] })
      // Đang đứng sẵn ở trang nhóm đó (vd. vừa bị xóa rồi được mời lại): `navigate` bên dưới không đổi trang,
      // nên phải tự hỏi lại máy chủ để trang hiện lại nội dung nhóm
      qc.invalidateQueries({ queryKey: ['workspace', res.workspace_id] })
      setOpen(false)
      navigate(`/workspaces/${res.workspace_id}`)
    },
    onError: (e) => alert(errorMessage(e)),
  })
  const decline = useMutation({
    mutationFn: declineInvite,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['notifications'] })
    },
    onError: (e) => alert(errorMessage(e)),
  })

  useEffect(() => {
    const onClick = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false)
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [])

  const unread = data?.unread_count ?? 0

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen((o) => !o)}
        className="relative rounded-xl p-2 text-slate-600 transition hover:bg-slate-100 hover:text-slate-900"
        aria-label={unread > 0 ? `Thông báo (${unread} chưa đọc)` : 'Thông báo'}
        aria-expanded={open}
      >
        <Bell className="size-5" aria-hidden="true" />
        {unread > 0 && (
          <span className="absolute -right-0.5 -top-0.5 min-w-[18px] animate-pop rounded-full bg-rose-600 px-1 text-center text-[11px] font-semibold leading-[18px] text-white shadow-sm">
            {unread > 9 ? '9+' : unread}
          </span>
        )}
      </button>

      {open && (
        <div className="absolute right-0 z-40 mt-2 w-[min(22rem,calc(100vw-2rem))] origin-top-right animate-pop overflow-hidden rounded-2xl border border-slate-200 bg-elevated shadow-xl">
          <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
            <span className="text-sm font-semibold">Thông báo</span>
            {unread > 0 && (
              <button className="text-xs text-brand-600 hover:underline" onClick={() => readAll.mutate()}>
                Đánh dấu đã đọc hết
              </button>
            )}
          </div>
          <ul className="max-h-96 overflow-y-auto">
            {data?.items.length === 0 && <li className="px-4 py-6 text-center text-sm text-slate-500">Chưa có thông báo</li>}
            {data?.items.map((n) => {
              const dest = target(n)
              return (
                <li key={n.id} className={n.is_read ? '' : 'bg-brand-50/50'}>
                  <button
                    type="button"
                    className={`flex w-full gap-3 px-4 py-3 text-left ${dest ? 'hover:bg-slate-50' : 'cursor-default'}`}
                    onClick={() => {
                      if (!dest) return
                      if (!n.is_read) readOne.mutate(n.id)
                      setOpen(false)
                      navigate(dest)
                    }}
                  >
                    <TypeIcon type={n.type} />
                    <span className="min-w-0 flex-1">
                      <span className="block text-sm text-slate-700">{text(n)}</span>
                      <span className="text-xs text-slate-400">
                        {n.payload.board_name ?? n.payload.workspace_name} · {timeAgo(n.created_at)}
                      </span>
                    </span>
                    {!n.is_read && <span className="mt-1.5 size-2 shrink-0 rounded-full bg-brand-500" aria-label="Chưa đọc" />}
                  </button>

                  {n.type === 'workspace_invite' && (
                    <div className="-mt-1 flex items-center gap-2 px-4 pb-3 pl-[3.75rem] text-xs">
                      {n.payload.status === 'pending' ? (
                        <>
                          <button
                            type="button"
                            disabled={accept.isPending || decline.isPending}
                            onClick={() => accept.mutate(n.id)}
                            className="inline-flex items-center gap-1 rounded-lg bg-brand-600 px-2.5 py-1 font-semibold text-white transition hover:bg-brand-700 disabled:opacity-50"
                          >
                            <Check className="size-3.5" aria-hidden="true" /> Chấp nhận
                          </button>
                          <button
                            type="button"
                            disabled={accept.isPending || decline.isPending}
                            onClick={() => decline.mutate(n.id)}
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-field px-2.5 py-1 font-medium text-slate-700 transition hover:bg-slate-100 disabled:opacity-50"
                          >
                            <X className="size-3.5" aria-hidden="true" /> Từ chối
                          </button>
                        </>
                      ) : n.payload.status === 'accepted' ? (
                        <span className="font-medium text-emerald-600">Đã tham gia nhóm</span>
                      ) : n.payload.status === 'declined' ? (
                        <span className="text-slate-400">Đã từ chối</span>
                      ) : (
                        <span className="text-slate-400">Lời mời không còn hiệu lực</span>
                      )}
                    </div>
                  )}

                  {n.type === 'name_claimed_member' && (
                    <div className="-mt-1 px-4 pb-3 pl-[3.75rem] text-xs">
                      {n.payload.undone ? (
                        <span className="text-slate-400">Đã hoàn tác</span>
                      ) : (
                        <button
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-field px-2 py-1 font-medium text-slate-700 transition hover:bg-slate-100 disabled:opacity-50"
                          disabled={undo.isPending}
                          title="Nhận nhầm / nhận bậy? Trả các việc về lại tên chữ và gỡ biệt danh vừa thêm"
                          onClick={() => {
                            if (!confirm(`Hoàn tác: các việc mang tên “${n.payload.name}” sẽ trở lại chưa có người nhận?`)) return
                            if (!n.is_read) readOne.mutate(n.id)
                            undo.mutate(n.payload.claim_id!)
                          }}
                        >
                          <Undo2 className="size-3.5" aria-hidden="true" /> Hoàn tác
                        </button>
                      )}
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        </div>
      )}
    </div>
  )
}
