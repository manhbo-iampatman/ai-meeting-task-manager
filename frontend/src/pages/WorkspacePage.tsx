import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowLeft, Clock, SquareKanban } from 'lucide-react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  addMember,
  cancelInvite,
  createBoard,
  deleteWorkspace,
  getWorkspace,
  regenerateInvite,
  removeMember,
  renameWorkspace,
  updateMember,
} from '../api/endpoints'
import type { Member, WorkspaceDetail } from '../api/types'
import Avatar from '../components/Avatar'
import MeetingsSection from '../components/meeting/MeetingsSection'
import PendingNamesSection from '../components/PendingNamesSection'
import { Button, ErrorText, Input, PageNotice, Spinner } from '../components/ui'
import { copyText, errorMessage, isNotFound, retryUnlessNotFound } from '../lib/utils'
import { NO_LONGER_MEMBER_TEXT, useLostAccess } from '../stores/access'
import { useAuth } from '../stores/auth'

function NicknameEditor({ ws, member, canEdit }: { ws: WorkspaceDetail; member: Member; canEdit: boolean }) {
  const qc = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState(member.nicknames.join(', '))
  const save = useMutation({
    mutationFn: (nicknames: string[]) => updateMember(ws.id, member.user.id, nicknames),
    onSuccess: () => {
      setEditing(false)
      qc.invalidateQueries({ queryKey: ['workspace', ws.id] })
    },
  })

  if (editing) {
    return (
      <div className="mt-1 space-y-1.5">
        <form
          className="flex gap-2"
          onSubmit={(e: FormEvent) => {
            e.preventDefault()
            save.mutate(
              value
                .split(',')
                .map((s) => s.trim())
                .filter(Boolean),
            )
          }}
        >
          <Input value={value} onChange={(e) => setValue(e.target.value)} placeholder="Biệt danh (cách nhau bằng dấu phẩy)" autoFocus />
          <Button type="submit" disabled={save.isPending}>
            Lưu
          </Button>
          <Button
            type="button"
            variant="ghost"
            onClick={() => {
              save.reset()
              setEditing(false)
            }}
          >
            Hủy
          </Button>
        </form>
        <ErrorText>{save.error && errorMessage(save.error)}</ErrorText>
      </div>
    )
  }
  return (
    <div className="mt-1 flex flex-wrap items-center gap-1">
      {member.nicknames.map((n) => (
        <span key={n} className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
          {n}
        </span>
      ))}
      {member.nicknames.length === 0 && <span className="text-xs text-slate-400">Chưa có biệt danh</span>}
      {canEdit && (
        <button
          className="text-xs text-brand-600 hover:underline"
          onClick={() => {
            save.reset()
            setValue(member.nicknames.join(', '))
            setEditing(true)
          }}
        >
          Sửa
        </button>
      )}
    </div>
  )
}

export default function WorkspacePage() {
  const id = Number(useParams().id)
  const me = useAuth((s) => s.user)!
  const qc = useQueryClient()
  const navigate = useNavigate()
  const { data: ws, isLoading, error } = useQuery({
    queryKey: ['workspace', id],
    queryFn: () => getWorkspace(id),
    retry: retryUnlessNotFound,
  })
  // Máy chủ vừa cắt kết nối realtime của nhóm này (mình bị xóa khỏi nhóm / tự rời nhóm ở tab khác)
  const lostAccess = useLostAccess(`workspaces/${id}`)

  const [boardName, setBoardName] = useState('')
  const [email, setEmail] = useState('')
  const [inviteSent, setInviteSent] = useState('')
  const [copied, setCopied] = useState(false)
  const inviteTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const copiedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    return () => {
      if (inviteTimerRef.current) clearTimeout(inviteTimerRef.current)
      if (copiedTimerRef.current) clearTimeout(copiedTimerRef.current)
    }
  }, [])

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['workspace', id] })
    qc.invalidateQueries({ queryKey: ['workspaces'] })
  }
  const newBoard = useMutation({
    mutationFn: (name: string) => createBoard(id, name),
    onSuccess: (b) => {
      setBoardName('')
      refresh()
      navigate(`/boards/${b.id}`)
    },
  })
  const invite = useMutation({
    mutationFn: (targetEmail: string) => addMember(id, targetEmail),
    onSuccess: (_data, targetEmail) => {
      setEmail((cur) => (cur.trim() === targetEmail ? '' : cur))
      setInviteSent(`Đã gửi lời mời tới ${targetEmail} — chờ họ bấm Chấp nhận trong Thông báo.`)
      refresh()
      if (inviteTimerRef.current) clearTimeout(inviteTimerRef.current)
      inviteTimerRef.current = setTimeout(() => {
        setInviteSent('')
        inviteTimerRef.current = null
      }, 5000)
    },
  })
  const cancelInv = useMutation({
    mutationFn: (inviteId: number) => cancelInvite(id, inviteId),
    onSuccess: refresh,
  })
  const remove = useMutation({ mutationFn: (userId: number) => removeMember(id, userId), onSuccess: refresh })
  const regen = useMutation({ mutationFn: () => regenerateInvite(id), onSuccess: refresh })
  const rename = useMutation({ mutationFn: (name: string) => renameWorkspace(id, name), onSuccess: refresh })
  const del = useMutation({
    mutationFn: () => deleteWorkspace(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['workspaces'] })
      navigate('/')
    },
  })

  if (isLoading) return <Spinner />
  if (lostAccess && isNotFound(error)) return <PageNotice>{NO_LONGER_MEMBER_TEXT}</PageNotice>
  if (error || !ws) return <p className="p-8 text-center text-rose-600">{errorMessage(error, 'Không tìm thấy nhóm')}</p>

  const isOwner = ws.my_role === 'owner'
  const inviteLink = `${window.location.origin}/join/${ws.invite_code}`
  const pendingInvites = ws.pending_invites ?? []

  return (
    <div className="mx-auto w-full max-w-5xl px-4 py-8">
      <Link to="/" className="text-sm text-slate-500 hover:underline">
        <ArrowLeft className="mr-1 inline size-4 align-[-3px]" aria-hidden="true" />
        Nhóm của bạn
      </Link>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <h1 className="text-2xl font-bold tracking-tight">{ws.name}</h1>
        {isOwner && (
          <button
            className="text-sm text-brand-600 hover:underline disabled:opacity-50"
            disabled={rename.isPending}
            onClick={() => {
              const name = prompt('Tên nhóm mới', ws.name)
              if (name?.trim()) rename.mutate(name.trim())
            }}
          >
            Đổi tên
          </button>
        )}
      </div>
      {rename.error && (
        <div className="mt-2">
          <ErrorText>{errorMessage(rename.error)}</ErrorText>
        </div>
      )}

      <div className="mt-6 grid gap-6 lg:grid-cols-[1fr_380px]">
        {/* ---- Bảng công việc ---- */}
        <section>
          <PendingNamesSection workspaceId={ws.id} />
          <h2 className="mb-3 font-semibold">Bảng công việc</h2>
          <div className="grid gap-3 sm:grid-cols-2">
            {ws.boards.map((b) => (
              <Link
                key={b.id}
                to={`/boards/${b.id}`}
                className="lift glass flex items-center gap-2.5 rounded-2xl border p-4 font-medium hover:border-brand-300"
              >
                <SquareKanban className="size-5 shrink-0 text-brand-600" aria-hidden="true" />
                {b.name}
              </Link>
            ))}
          </div>
          <form
            className="mt-3 flex max-w-md gap-2"
            onSubmit={(e: FormEvent) => {
              e.preventDefault()
              const name = boardName.trim()
              if (name) newBoard.mutate(name)
            }}
          >
            <Input value={boardName} onChange={(e) => setBoardName(e.target.value)} placeholder="Tên bảng mới" />
            <Button type="submit" variant="secondary" disabled={newBoard.isPending}>
              + Thêm bảng
            </Button>
          </form>
          {newBoard.error && (
            <div className="mt-2 max-w-md">
              <ErrorText>{errorMessage(newBoard.error)}</ErrorText>
            </div>
          )}

          <MeetingsSection workspaceId={ws.id} />
        </section>

        {/* ---- Thành viên ---- */}
        <section className="glass rounded-2xl border p-5">
          <h2 className="font-semibold">Thành viên ({ws.members.length})</h2>
          <p className="mb-3 text-xs text-slate-500">
            Biệt danh giúp AI nhận ra ai được giao việc khi nghe cuộc họp.
          </p>
          <ul className="divide-y divide-slate-100">
            {ws.members.map((m) => (
              <li key={m.user.id} className="flex gap-3 py-3">
                <Avatar user={m.user} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium">{m.user.full_name}</span>
                    {m.role === 'owner' && (
                      <span className="rounded-full bg-brand-50 px-2 py-0.5 text-[11px] text-brand-700">Trưởng nhóm</span>
                    )}
                    {m.user.id === me.id && <span className="text-[11px] text-slate-400">(bạn)</span>}
                  </div>
                  <div className="truncate text-xs text-slate-500">{m.user.email}</div>
                  <NicknameEditor ws={ws} member={m} canEdit={isOwner || m.user.id === me.id} />
                </div>
                {m.role !== 'owner' && (isOwner || m.user.id === me.id) && (
                  <button
                    className="self-start text-xs text-rose-600 hover:underline disabled:opacity-50"
                    disabled={remove.isPending}
                    onClick={() => {
                      const self = m.user.id === me.id
                      const question = self
                        ? 'Rời khỏi nhóm này?'
                        : `Xóa ${m.user.full_name} khỏi nhóm?\n\nNgười này sẽ KHÔNG tự vào lại được bằng link mời hay link phòng họp. Muốn cho vào lại: mời bằng email.`
                      if (confirm(question)) {
                        remove.mutate(m.user.id, { onSuccess: () => self && navigate('/') })
                      }
                    }}
                  >
                    {m.user.id === me.id ? 'Rời nhóm' : 'Xóa'}
                  </button>
                )}
              </li>
            ))}
          </ul>
          {remove.error && (
            <div className="mt-2">
              <ErrorText>{errorMessage(remove.error)}</ErrorText>
            </div>
          )}

          {isOwner && pendingInvites.length > 0 && (
            <div className="mt-3 rounded-xl bg-amber-50/70 p-3">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-800">
                <Clock className="size-3.5" aria-hidden="true" />
                Đang chờ xác nhận ({pendingInvites.length})
              </div>
              <ul className="mt-2 space-y-2">
                {pendingInvites.map((inv) => (
                  <li key={inv.id} className="flex items-center gap-2.5">
                    <Avatar user={inv.user} size="sm" />
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-xs font-medium text-slate-800">{inv.user.full_name}</div>
                      <div className="truncate text-[11px] text-slate-500">{inv.user.email}</div>
                    </div>
                    <button
                      type="button"
                      disabled={cancelInv.isPending}
                      onClick={() => cancelInv.mutate(inv.id)}
                      className="text-xs font-medium text-rose-600 hover:underline disabled:opacity-50"
                    >
                      Hủy
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {cancelInv.error && (
            <div className="mt-2">
              <ErrorText>{errorMessage(cancelInv.error)}</ErrorText>
            </div>
          )}

          {/* Mời thành viên */}
          <div className="mt-4 border-t border-slate-100 pt-4">
            <h3 className="text-sm font-semibold">Mời bằng link</h3>
            <div className="mt-2 flex gap-2">
              <Input readOnly value={inviteLink} onFocus={(e) => e.target.select()} className="text-xs" />
              <Button
                variant="secondary"
                onClick={async () => {
                  if (await copyText(inviteLink)) {
                    setCopied(true)
                    if (copiedTimerRef.current) clearTimeout(copiedTimerRef.current)
                    copiedTimerRef.current = setTimeout(() => {
                      setCopied(false)
                      copiedTimerRef.current = null
                    }, 1500)
                  }
                }}
              >
                {copied ? 'Đã chép' : 'Chép'}
              </Button>
            </div>
            {isOwner && (
              <button
                className="mt-1 text-xs text-slate-500 hover:underline disabled:opacity-50"
                disabled={regen.isPending}
                onClick={() => confirm('Đổi mã mời? Link cũ sẽ không dùng được nữa.') && regen.mutate()}
              >
                Đổi mã mời
              </button>
            )}
            {regen.error && (
              <div className="mt-2">
                <ErrorText>{errorMessage(regen.error)}</ErrorText>
              </div>
            )}

            {isOwner && (
              <form
                className="mt-4"
                onSubmit={(e: FormEvent) => {
                  e.preventDefault()
                  if (inviteTimerRef.current) {
                    clearTimeout(inviteTimerRef.current)
                    inviteTimerRef.current = null
                  }
                  setInviteSent('')
                  const targetEmail = email.trim()
                  if (targetEmail) invite.mutate(targetEmail)
                }}
              >
                <h3 className="text-sm font-semibold">Mời bằng email</h3>
                <div className="mt-2 flex gap-2">
                  <Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="email@gmail.com" />
                  <Button type="submit" loading={invite.isPending}>
                    Mời
                  </Button>
                </div>
                {inviteSent && <p className="mt-2 text-xs font-medium text-emerald-600">{inviteSent}</p>}
                <div className="mt-2">
                  <ErrorText>{invite.error && errorMessage(invite.error)}</ErrorText>
                </div>
              </form>
            )}
          </div>

          {isOwner && (
            <button
              className="mt-6 text-xs text-rose-600 hover:underline disabled:opacity-50"
              disabled={del.isPending}
              onClick={() => confirm(`Xóa nhóm “${ws.name}” cùng TOÀN BỘ bảng và công việc? Không thể hoàn tác.`) && del.mutate()}
            >
              Xóa nhóm
            </button>
          )}
          {del.error && (
            <div className="mt-2">
              <ErrorText>{errorMessage(del.error)}</ErrorText>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
