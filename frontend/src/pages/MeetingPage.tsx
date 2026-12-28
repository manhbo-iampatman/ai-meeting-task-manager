import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, Check, Hourglass, RotateCw, Sparkles } from 'lucide-react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  deleteMeeting,
  getMeeting,
  getMeetingAudioUrl,
  getWorkspace,
  mergeLateTrack,
  polishTranscript,
  retryMeeting,
  summarizeMeeting,
  updateMeeting,
  updateTranscript,
} from '../api/endpoints'
import type { MeetingDetail, Segment } from '../api/types'
import ExtractedTasksView from '../components/meeting/ExtractedTasksView'
import MeetingStatusBadge from '../components/meeting/MeetingStatusBadge'
import { SourceLabel } from '../components/meeting/SourceIcon'
import SummaryView from '../components/meeting/SummaryView'
import TranscriptView from '../components/meeting/TranscriptView'
import { Button, ErrorText, FIELD, PageNotice, Spinner } from '../components/ui'
import { useWorkspaceSocket } from '../hooks/useWorkspaceSocket'
import { describeSttModel } from '../lib/sttModel'
import {
  copyText,
  errorMessage,
  formatBytes,
  formatClock,
  formatDate,
  formatDateTime,
  isNotFound,
  isSummaryQueued,
  retryUnlessNotFound,
} from '../lib/utils'
import { NO_LONGER_MEMBER_TEXT, useLostAccess } from '../stores/access'

const PROCESSING = new Set(['queued', 'transcribing', 'summarizing'])

/** Các bước xử lý — hiển thị dạng "đường đi" để người dùng biết hệ thống đang ở đâu. */
/** Dòng "Nhận dạng giọng nói" trong thẻ thông tin cuộc họp; báo rõ khi phải dùng Whisper dự phòng. */
function SttModelRow({ raw, online }: { raw: string; online: boolean }) {
  const info = describeSttModel(raw)
  return (
    <>
      <div className="flex justify-between gap-2">
        <dt className="shrink-0">Nhận dạng</dt>
        <dd className="truncate text-right" title={raw}>
          {info.label}
          {info.where && <span className="text-slate-400"> · {info.where}</span>}
        </dd>
      </div>
      {info.fallbackFrom && (
        <p className="rounded-lg bg-amber-50 px-2.5 py-1.5 text-xs text-amber-800">
          {info.fallbackFrom} bị lỗi lúc xử lý (mất mạng, quá tải hoặc hết hạn mức) nên{' '}
          {online ? 'ghi âm của ít nhất một người đã được' : 'đã được'} nhận dạng bằng Whisper trên máy làm dự phòng —{' '}
          {online ? 'phần đó' : 'bản ghi'} có thể kém chính xác hơn.
        </p>
      )}
    </>
  )
}

function Pipeline({ m }: { m: MeetingDetail }) {
  // Đang chờ worker nhận việc: chờ chuyển giọng nói (`queued`) hoặc đã bấm Tóm tắt nhưng còn xếp hàng
  const summaryQueued = isSummaryQueued(m.status, m.progress)
  const waitingForWorker = m.status === 'queued' || summaryQueued
  const phase = waitingForWorker ? 'waiting' : m.status
  const [waitedPhase, setWaitedPhase] = useState<string | null>(null)
  const waitedLong = waitedPhase === phase
  useEffect(() => {
    // Chờ worker quá 15 giây → có thể worker đang bận / chưa chạy.
    // AI ĐÃ BẮT ĐẦU tóm tắt mà quá 20 giây (bình thường 3–20 giây) → có thể Gemini đang quá tải.
    const ms = phase === 'waiting' ? 15000 : phase === 'summarizing' ? 20000 : 0
    if (!ms) return
    const t = setTimeout(() => setWaitedPhase(phase), ms)
    return () => clearTimeout(t)
  }, [phase])

  const hasTranscript = m.status === 'transcribed' || m.status === 'summarizing' || m.status === 'review'
  const online = m.source_type === 'online'
  const steps = [
    {
      key: 'upload',
      label: m.source_type === 'text' ? 'Nhận văn bản' : online ? 'Nhận ghi âm riêng của từng người' : 'Tải file lên',
      state: 'done',
    },
    {
      key: 'queue',
      label: 'Chờ trong hàng đợi',
      state: m.status === 'queued' ? 'active' : m.status === 'transcribing' || hasTranscript ? 'done' : 'idle',
    },
    {
      key: 'stt',
      label:
        m.source_type === 'text'
          ? 'Bản ghi (văn bản có sẵn)'
          : online
            ? 'Chuyển giọng nói → văn bản, lần lượt từng người, ghép theo thời gian'
            : 'Chuyển giọng nói → văn bản',
      state: m.status === 'transcribing' ? 'active' : hasTranscript ? 'done' : m.status === 'failed' ? 'error' : 'idle',
    },
    {
      key: 'llm',
      label: 'AI tóm tắt & tách đầu việc (LLM)',
      state: m.status === 'summarizing' ? 'active' : m.status === 'review' ? 'done' : 'idle',
    },
  ]
  const dot = {
    done: 'bg-emerald-500 text-white',
    active: 'bg-brand-500 text-white animate-pulse',
    error: 'bg-rose-500 text-white',
    idle: 'bg-slate-200 text-slate-500',
  } as const

  return (
    <div className="glass rounded-2xl border p-5">
      <ol className="space-y-3">
        {steps.map((s, i) => (
          <li key={s.key} className="flex items-center gap-3">
            <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${dot[s.state as keyof typeof dot]}`}>
              {s.state === 'done' ? <Check className="size-3.5" aria-hidden="true" /> : s.state === 'error' ? '!' : i + 1}
            </span>
            <span className={`text-sm ${s.state === 'idle' ? 'text-slate-400' : 'text-slate-700'}`}>{s.label}</span>
          </li>
        ))}
      </ol>

      {m.status === 'transcribing' && (
        <div className="mt-5">
          <div className="mb-1 flex justify-between text-xs text-slate-600">
            {/* Bộ nhận dạng chọn trong backend/.env (ElevenLabs / Gemini / Whisper) → ghi chung chung;
                làm xong thì thẻ "Thông tin" ghi đúng bộ đã dùng */}
            <span>Đang nhận dạng giọng nói…</span>
            <span>{m.progress}%</span>
          </div>
          <div className="h-2.5 overflow-hidden rounded-full bg-slate-100">
            <div className="h-full rounded-full bg-brand-500 transition-all duration-700" style={{ width: `${Math.max(3, m.progress)}%` }} />
          </div>
          <p className="mt-2 text-xs text-slate-500">Bạn có thể rời trang này — hệ thống vẫn xử lý và tự cập nhật khi xong.</p>
        </div>
      )}
      {summaryQueued && (
        <p className="mt-5 text-xs text-slate-600">
          <Hourglass className="mr-1 inline size-3.5 align-[-2px]" aria-hidden="true" />
          Đang chờ đến lượt tóm tắt…
        </p>
      )}
      {m.status === 'summarizing' && !summaryQueued && (
        <div className="mt-5">
          <div className="mb-1 flex justify-between text-xs text-slate-600">
            <span>AI đang đọc bản ghi để viết biên bản và tách đầu việc…</span>
            <span>{m.progress}%</span>
          </div>
          <div className="h-2.5 overflow-hidden rounded-full bg-slate-100">
            <div className="h-full animate-pulse rounded-full bg-violet-500 transition-all duration-700" style={{ width: `${Math.max(8, m.progress)}%` }} />
          </div>
          <p className="mt-2 text-xs text-slate-500">Thường mất 10–30 giây. Bạn có thể rời trang này — hệ thống tự cập nhật khi xong.</p>
          {m.status_note ? (
            <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">{m.status_note}</p>
          ) : (
            waitedLong && (
              <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">
                Gemini đang trả lời chậm hơn bình thường (có thể đang quá tải). Nếu quá thời gian chờ, hệ thống sẽ tự
                chuyển sang mô hình dự phòng.
              </p>
            )
          )}
        </div>
      )}
      {waitingForWorker && waitedLong && (
        <p className="mt-4 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">
          Chờ hơi lâu? <b>Worker AI</b> có thể đang bận xử lý cuộc họp khác, hoặc chưa được bật. Nếu chưa bật: mở terminal
          trong thư mục <code>backend</code> và chạy <code className="rounded bg-amber-100 px-1">python -m app.workers.worker</code>
        </p>
      )}
    </div>
  )
}

export default function MeetingPage() {
  const id = Number(useParams().id)
  const qc = useQueryClient()
  const navigate = useNavigate()
  const audioRef = useRef<HTMLAudioElement>(null)
  const [copied, setCopied] = useState(false)
  const copiedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    return () => {
      if (copiedTimerRef.current) clearTimeout(copiedTimerRef.current)
    }
  }, [])

  const { data: m, isLoading, error } = useQuery({
    queryKey: ['meeting', id],
    queryFn: () => getMeeting(id),
    retry: retryUnlessNotFound,
    // Dự phòng khi mất WebSocket: đang xử lý (hoặc Online Meeting đang chờ ghi âm gửi về) thì cứ 5 giây hỏi lại 1 lần
    refetchInterval: (q) => {
      const d = q.state.data
      return d && (PROCESSING.has(d.status) || (d.source_type === 'online' && d.status === 'uploaded')) ? 5000 : false
    },
  })
  // Khóa phiên bản âm thanh: chỉ đổi khi file ghi âm thực sự đổi (remux .webm xong, hoàn tất nhận dạng,
  // hoặc trộn thêm ghi âm người đến muộn) — không nạp lại khi chỉ sửa chữ / tóm tắt / duyệt thẻ.
  const audioReady = m
    ? m.status === 'transcribed' || m.status === 'summarizing' || m.status === 'review' || m.status === 'done'
    : false
  const mergedTracksKey = (m?.tracks ?? [])
    .filter((t) => t.merged)
    .map((t) => t.id)
    .sort((a, b) => a - b)
    .join(',')
  const audioVersion = m
    ? `${audioReady ? 1 : 0}:${m.audio_size ?? 0}:${m.duration_sec ?? m.transcript?.duration_sec ?? 0}:${mergedTracksKey}`
    : ''
  // Link nghe lại ghi âm kèm "vé" riêng (hết hạn sau 12 giờ). Giữ nguyên link suốt lúc xem trang
  // (staleTime: Infinity), chỉ cấp lại khi `audioVersion` đổi để <audio> nạp bản đã remux / trộn mới.
  const { data: audioUrl } = useQuery({
    queryKey: ['meeting-audio', id, audioVersion],
    queryFn: () => getMeetingAudioUrl(id),
    enabled: !!m?.has_audio,
    staleTime: Infinity,
  })
  const audioSrc = audioUrl
    ? `${audioUrl}${audioUrl.includes('?') ? '&' : '?'}v=${encodeURIComponent(audioVersion)}`
    : undefined
  const live = useWorkspaceSocket(m?.workspace_id)
  // Máy chủ vừa cắt kết nối realtime của nhóm (mình bị xóa khỏi nhóm / tự rời nhóm ở tab khác)
  const lostAccess = useLostAccess(m ? `workspaces/${m.workspace_id}` : null)
  // Thành viên + bảng của nhóm: để chọn người làm và chọn bảng khi duyệt đầu việc (GĐ5)
  const { data: ws } = useQuery({
    queryKey: ['workspace', m?.workspace_id],
    queryFn: () => getWorkspace(m!.workspace_id),
    enabled: !!m?.can_review,
  })

  const setData = (d: MeetingDetail) => {
    qc.setQueryData(['meeting', id], d)
    qc.invalidateQueries({ queryKey: ['meetings', d.workspace_id] })
  }
  const retry = useMutation({ mutationFn: () => retryMeeting(id), onSuccess: setData })
  const summarize = useMutation({ mutationFn: () => summarizeMeeting(id), onSuccess: setData })
  const rename = useMutation({ mutationFn: (title: string) => updateMeeting(id, { title }), onSuccess: setData })
  // Đổi ngày họp (B9): máy chủ tự tính lại hạn chót của đầu việc CHƯA đẩy lên bảng; việc đã lên bảng giữ nguyên
  const [dateDraft, setDateDraft] = useState<string | null>(null)
  const [dateNotice, setDateNotice] = useState<string | null>(null)
  const changeDate = useMutation({
    mutationFn: (meeting_date: string) => updateMeeting(id, { meeting_date }),
    onSuccess: (d) => {
      const before = new Map((m?.extracted_tasks ?? []).map((t) => [t.id, t.due_date]))
      const recalculated = d.extracted_tasks.filter((t) => before.has(t.id) && before.get(t.id) !== t.due_date).length
      const onBoard = d.extracted_tasks.filter((t) => t.status === 'accepted' && t.due_date).length
      const parts = [`Đã đổi ngày họp sang ${formatDate(d.meeting_date)}.`]
      if (recalculated > 0) parts.push(`Đã tính lại hạn chót cho ${recalculated} đầu việc chưa đẩy lên bảng.`)
      if (onBoard > 0) parts.push(`${onBoard} việc đã lên bảng giữ nguyên hạn cũ — sửa trên bảng nếu cần.`)
      setDateNotice(parts.join(' '))
      setDateDraft(null)
      setData(d)
    },
  })
  const save = useMutation({ mutationFn: (segs: Segment[]) => updateTranscript(id, segs), onSuccess: setData })
  const polish = useMutation({ mutationFn: () => polishTranscript(id), onSuccess: setData })
  const mergeTrack = useMutation({ mutationFn: (trackId: number) => mergeLateTrack(id, trackId), onSuccess: setData })
  // Người đang được nhận dạng lại (bấm "Thử lại phần của …") — để hiện "đang thử lại" thay vì im lặng
  const [retryingTracks, setRetryingTracks] = useState<number[]>([])
  const remove = useMutation({
    mutationFn: () => deleteMeeting(id),
    onSuccess: () => {
      if (m) qc.invalidateQueries({ queryKey: ['meetings', m.workspace_id] })
      navigate(m ? `/workspaces/${m.workspace_id}` : '/')
    },
  })

  if (isLoading) return <Spinner />
  if (lostAccess && isNotFound(error)) return <PageNotice>{NO_LONGER_MEMBER_TEXT}</PageNotice>
  if (!m) return <p className="p-8 text-center text-rose-600">{errorMessage(error, 'Không tìm thấy cuộc họp')}</p>

  const tr = m.transcript
  const processing = PROCESSING.has(m.status)
  // Đang chuyển giọng nói thì chưa có bản ghi để hiện; đang tóm tắt thì vẫn hiện (chỉ khóa nút sửa)
  const transcribing = m.status === 'queued' || m.status === 'transcribing'
  // Lỗi ở bước tóm tắt: bản ghi vẫn còn, trạng thái quay về "đã có bản ghi" / "chờ duyệt" kèm thông báo lỗi
  const summarizeError = m.status !== 'failed' && !processing ? m.error : null
  const speed = tr?.duration_sec && tr?.processing_sec ? tr.duration_sec / tr.processing_sec : null
  // Online Meeting: người có ghi âm nhưng trình duyệt chưa báo "gửi xong" → bản ghi có thể thiếu lời của họ
  const missingTracks = (m.tracks ?? []).filter((t) => t.has_audio && !t.finished)
  // Nhận dạng ghi âm của người này bị lỗi → bản ghi thiếu lời họ (cả cuộc họp lỗi thì đã có nút Thử lại chung)
  const failedTracks = m.status === 'failed' ? [] : (m.tracks ?? []).filter((t) => t.stt_error)
  // Lỗi của các nút quản lý cuộc họp (đổi tên / đổi ngày / nhận dạng lại / xóa) — hiện lỗi đầu tiên
  const manageError = rename.error || changeDate.error || (m.status !== 'failed' && retry.error) || remove.error
  const retryingNow = (m.tracks ?? []).filter(
    (t) => retryingTracks.includes(t.id) && !t.stt_error && !t.merged && !t.pending,
  )

  const handleCopy = async () => {
    if (!tr) return
    if (await copyText(tr.full_text)) {
      setCopied(true)
      if (copiedTimerRef.current) clearTimeout(copiedTimerRef.current)
      copiedTimerRef.current = setTimeout(() => {
        setCopied(false)
        copiedTimerRef.current = null
      }, 1500)
    }
  }
  const downloadText = () => {
    if (!tr) return
    const lines = tr.segments.map((s) => {
      const text = s.speaker ? `${s.speaker}: ${s.text}` : s.text
      return s.start != null ? `[${formatClock(s.start)}] ${text}` : text
    })
    const blob = new Blob([`${m.title} — ${formatDate(m.meeting_date)}\n\n${lines.join('\n')}\n`], { type: 'text/plain;charset=utf-8' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${m.title}.txt`
    a.click()
    URL.revokeObjectURL(a.href)
  }

  return (
    <div className="mx-auto w-full max-w-5xl px-4 py-8">
      <Link to={`/workspaces/${m.workspace_id}`} className="text-sm text-slate-500 hover:underline">
        <ArrowLeft className="mr-1 inline size-4 align-[-3px]" aria-hidden="true" />
        Về trang nhóm
      </Link>

      <div className="mt-2 flex flex-wrap items-center gap-3">
        <h1 className="text-2xl font-bold tracking-tight">{m.title}</h1>
        <MeetingStatusBadge status={m.status} progress={m.progress} />
        <span
          className={`flex items-center gap-1 text-xs ${live ? 'text-emerald-600' : 'text-slate-400'}`}
          title={live ? 'Tiến độ cập nhật theo thời gian thực' : 'Mất kết nối realtime — đang hỏi lại mỗi 5 giây'}
        >
          <span className={`h-2 w-2 rounded-full ${live ? 'bg-emerald-500' : 'bg-slate-300'}`} />
          {live ? 'Trực tuyến' : 'Ngoại tuyến'}
        </span>
      </div>
      <p className="mt-1 text-sm text-slate-500">
        Ngày họp {formatDate(m.meeting_date)} · tạo lúc {formatDateTime(m.created_at)}
      </p>

      <div className="mt-6 grid gap-6 lg:grid-cols-[1fr_300px]">
        <div className="min-w-0 space-y-4">
          {m.has_audio && (
            <div className="glass rounded-2xl border p-3">
              {/* Chưa có link thì vẫn hiện thẻ <audio> (không src) để thanh phát không "nhảy" bố cục */}
              <audio ref={audioRef} controls preload="metadata" src={audioSrc} className="w-full" />
            </div>
          )}

          {m.status === 'failed' && (
            <div className="space-y-3 rounded-xl border border-rose-200 bg-rose-50 p-4">
              <p className="text-sm font-medium text-rose-700">Xử lý ghi âm thất bại</p>
              <p className="break-words text-sm text-rose-700">{m.error}</p>
              {m.can_review && m.source_type !== 'text' && (m.has_audio || m.tracks.some((t) => t.has_audio)) && (
                <Button onClick={() => retry.mutate()} disabled={retry.isPending}>
                  <RotateCw aria-hidden="true" /> Thử lại
                </Button>
              )}
              {m.can_review && <ErrorText>{retry.error && errorMessage(retry.error)}</ErrorText>}
            </div>
          )}

          {/* Online Meeting vừa kết thúc: chờ trình duyệt của mọi người gửi nốt ghi âm (tối đa 2 phút) */}
          {m.source_type === 'online' && m.status === 'uploaded' && (
            <div className="rounded-xl border border-sky-200 bg-sky-50 p-4 text-sm text-sky-800">
              <p className="font-medium">
                <Hourglass className="mr-1 inline size-4 align-[-3px]" aria-hidden="true" />
                {m.status_note ?? 'Đang chờ ghi âm của mọi người gửi về…'}</p>
              <p className="mt-1 text-xs">
                Mỗi người ghi âm bằng mic của mình. Đủ ghi âm của mọi người (hoặc sau tối đa 2 phút) hệ thống sẽ tự chuyển
                thành bản ghi có tên người nói.
              </p>
              {m.tracks.length > 0 && (
                <p className="mt-2 text-xs">
                  {m.tracks.map((t) => `${t.speaker_name} ${t.finished ? '✓' : '…'}`).join(' · ')}
                </p>
              )}
            </div>
          )}

          {(processing || (m.status === 'failed' && !tr)) && <Pipeline m={m} />}

          {/* Online Meeting: ghi âm của ai đó chưa về đủ, hoặc về muộn đang chờ đưa vào bản ghi */}
          {m.source_type === 'online' && m.status !== 'uploaded' && !transcribing && (
            <>
              {missingTracks.length > 0 && (
                <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800">
                  <p className="font-medium">Thiếu ghi âm của {missingTracks.map((t) => t.speaker_name).join(', ')}</p>
                  <p className="mt-1 text-xs">
                    Trình duyệt của người này chưa gửi hết (rớt mạng hoặc đóng tab đột ngột), nên bản ghi có thể thiếu lời của
                    họ. Khi họ mở lại MeetFlow, phần còn lại sẽ tự được gửi lên và bổ sung.
                  </p>
                </div>
              )}
              {failedTracks.map((t) => (
                <div key={`failed-${t.id}`} className="flex flex-wrap items-center gap-3 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
                  <div className="min-w-0 flex-1">
                    <p>
                      <b>Không nhận dạng được ghi âm của {t.speaker_name}</b> — bản ghi đang <b>thiếu lời của người này</b>.
                    </p>
                    <p className="mt-1 break-words text-xs text-amber-800">Lý do: {t.stt_error}</p>
                  </div>
                  {m.can_review && (
                    <Button
                      variant="secondary"
                      disabled={mergeTrack.isPending || processing}
                      onClick={() =>
                        (!m.summary ||
                          confirm(
                            `Nhận dạng lại ghi âm của ${t.speaker_name} rồi đưa vào bản ghi? Câu của những người khác (kể cả chỗ đã sửa tay) được giữ nguyên. ` +
                              'Cuộc họp đã tóm tắt — xong bạn nên bấm Tóm tắt lại.',
                          )) &&
                        mergeTrack.mutate(t.id, { onSuccess: () => setRetryingTracks((ids) => [...ids, t.id]) })
                      }
                    >
                      <RotateCw aria-hidden="true" /> Thử lại phần của {t.speaker_name}
                    </Button>
                  )}
                </div>
              ))}
              {retryingNow.map((t) => (
                <p key={`retrying-${t.id}`} className="rounded-xl border border-brand-200 bg-brand-50 px-4 py-3 text-sm text-brand-900">
                  <Hourglass className="mr-1 inline size-4 align-[-3px]" aria-hidden="true" />
                  Đang nhận dạng lại ghi âm của {t.speaker_name}… Trang sẽ tự cập nhật khi xong.
                </p>
              ))}
              {m.tracks
                .filter((t) => t.pending)
                .map((t) => (
                  <div key={t.id} className="flex flex-wrap items-center gap-3 rounded-xl border border-brand-200 bg-brand-50 p-4 text-sm text-brand-900">
                    <p className="min-w-0 flex-1">
                      <b>Ghi âm đến muộn của {t.speaker_name} đã về.</b> Bản ghi đã được sửa tay hoặc đã tóm tắt nên hệ thống
                      không tự thêm vào.
                    </p>
                    {m.can_review && (
                      <Button
                        disabled={mergeTrack.isPending || processing}
                        onClick={() =>
                          confirm(
                            `Đưa lời của ${t.speaker_name} vào bản ghi? Câu của những người khác (kể cả chỗ đã sửa tay) được giữ nguyên. ` +
                              'Nếu đã tóm tắt, bạn nên bấm tóm tắt lại sau đó.',
                          ) && mergeTrack.mutate(t.id)
                        }
                      >
                        Bổ sung ghi âm của {t.speaker_name}
                      </Button>
                    )}
                  </div>
                ))}
              <ErrorText>{mergeTrack.error && errorMessage(mergeTrack.error)}</ErrorText>
            </>
          )}

          {summarizeError && (
            <div className="space-y-2 rounded-xl border border-amber-200 bg-amber-50 p-4">
              <p className="text-sm font-medium text-amber-800">AI chưa tóm tắt được cuộc họp</p>
              <p className="break-words text-sm text-amber-800">{summarizeError}</p>
              <p className="text-xs text-amber-700">
                Bản ghi vẫn còn nguyên{m.summary ? ', kết quả tóm tắt lần trước vẫn được giữ' : ''}.
                {m.can_review && ' Bấm nút tóm tắt ở cột bên phải để thử lại.'}
              </p>
            </div>
          )}

          {m.summary && !transcribing && (
            <>
              <SummaryView summary={m.summary} />
              <ExtractedTasksView
                key={m.id}
                meeting={m}
                members={ws?.members.map((x) => x.user) ?? []}
                boards={ws?.boards ?? []}
                inviteCode={ws?.invite_code}
                audioRef={audioRef}
                onChange={setData}
              />
            </>
          )}

          {tr && !transcribing && (
            <TranscriptView
              segments={tr.segments}
              audioRef={audioRef}
              editable={m.can_review && !processing}
              saving={save.isPending}
              onSave={m.can_review ? (segs) => save.mutateAsync(segs) : undefined}
              polishing={polish.isPending}
              polishError={m.can_review && polish.error ? errorMessage(polish.error) : null}
              onPolish={m.can_review ? () => polish.mutate() : undefined}
            />
          )}
          {m.can_review && <ErrorText>{save.error && errorMessage(save.error)}</ErrorText>}
        </div>

        <aside className="space-y-4">
          <div className="glass rounded-2xl border p-4 text-sm">
            <h3 className="mb-2 font-semibold">Thông tin</h3>
            <dl className="space-y-1.5 text-slate-600">
              <div className="flex justify-between gap-2">
                <dt>Nguồn</dt>
                <dd className="text-right">
                  <SourceLabel type={m.source_type} />
                </dd>
              </div>
              {m.audio_filename && (
                <div className="flex justify-between gap-2">
                  <dt>File</dt>
                  <dd className="truncate text-right" title={m.audio_filename}>
                    {m.audio_filename} <span className="text-slate-400">({formatBytes(m.audio_size)})</span>
                  </dd>
                </div>
              )}
              {tr?.duration_sec != null && (
                <div className="flex justify-between gap-2">
                  <dt>Thời lượng</dt>
                  <dd>{formatClock(tr.duration_sec)}</dd>
                </div>
              )}
              {tr?.processing_sec != null && (
                <div className="flex justify-between gap-2">
                  <dt>Thời gian xử lý</dt>
                  <dd>
                    {tr.processing_sec.toFixed(1)} giây{speed && <span className="text-slate-400"> (×{speed.toFixed(1)})</span>}
                  </dd>
                </div>
              )}
              {tr?.stt_model && <SttModelRow raw={tr.stt_model} online={m.source_type === 'online'} />}
              {tr?.edited && (
                <div className="flex justify-between gap-2">
                  <dt>Chỉnh sửa</dt>
                  <dd className="text-amber-600">Đã sửa tay</dd>
                </div>
              )}
            </dl>
            {tr && (
              <div className="mt-3 flex gap-2">
                <Button variant="secondary" className="flex-1" onClick={handleCopy}>
                  {copied ? 'Đã chép' : 'Sao chép'}
                </Button>
                <Button variant="secondary" className="flex-1" onClick={downloadText}>
                  Tải .txt
                </Button>
              </div>
            )}
          </div>

          {m.can_review && tr && !transcribing && (
            <div className="rounded-xl border border-dashed border-brand-200 bg-brand-50/50 p-4 text-sm">
              <h3 className="font-semibold text-brand-800">{m.summary ? 'Tóm tắt bằng AI' : 'Bước tiếp theo'}</h3>
              <p className="mt-1 text-brand-900/70">
                {m.summary ? (
                  <>
                    Đã có biên bản,{' '}
                    <b>{m.extracted_tasks.filter((t) => t.status !== 'accepted').length} đầu việc chờ duyệt</b>
                    {m.extracted_tasks.some((t) => t.status === 'accepted') && (
                      <> và {m.extracted_tasks.filter((t) => t.status === 'accepted').length} việc đã lên bảng</>
                    )}
                    . Sửa bản ghi rồi tóm tắt lại nếu thấy AI hiểu sai.
                  </>
                ) : (
                  <>
                    Kiểm tra bản ghi (nhất là <b>tên người</b> và <b>ngày tháng</b>), rồi để AI tóm tắt và tách danh sách{' '}
                    <b>Ai làm – Làm gì – Hạn chót</b>.
                  </>
                )}
              </p>
              <Button
                className="mt-3 w-full"
                variant={m.summary ? 'secondary' : 'primary'}
                disabled={processing || summarize.isPending || polish.isPending}
                onClick={() => {
                  if (
                    m.summary &&
                    !confirm(
                      'Tóm tắt lại? Biên bản và các đầu việc CHƯA đẩy sẽ được thay bằng kết quả mới. ' +
                        'Việc đã lên bảng được giữ nguyên; việc mới trùng với chúng sẽ được bỏ tick sẵn.',
                    )
                  )
                    return
                  summarize.mutate()
                }}
              >
                {m.status === 'summarizing' ? (
                  isSummaryQueued(m.status, m.progress) ? 'Đang chờ đến lượt…' : 'AI đang tóm tắt…'
                ) : m.summary ? (
                  <>
                    <RotateCw aria-hidden="true" /> Tóm tắt lại
                  </>
                ) : (
                  <>
                    <Sparkles aria-hidden="true" /> Tóm tắt & tạo đầu việc
                  </>
                )}
              </Button>
              <div className="mt-2">
                <ErrorText>{summarize.error && errorMessage(summarize.error)}</ErrorText>
              </div>
            </div>
          )}

          {m.can_review && (
            <div className="flex flex-col items-start gap-1">
              <button
                type="button"
                disabled={rename.isPending}
                className="text-sm text-slate-600 hover:underline disabled:cursor-not-allowed disabled:opacity-50"
                onClick={() => {
                  const t = prompt('Tên cuộc họp', m.title)
                  if (t?.trim()) rename.mutate(t.trim())
                }}
              >
                Đổi tên
              </button>
              {dateDraft === null ? (
                <button
                  type="button"
                  disabled={processing}
                  title={processing ? 'Đợi xử lý xong rồi đổi ngày họp' : undefined}
                  className="text-sm text-slate-600 hover:underline disabled:cursor-not-allowed disabled:opacity-50"
                  onClick={() => {
                    setDateNotice(null)
                    setDateDraft(m.meeting_date)
                  }}
                >
                  Đổi ngày họp
                </button>
              ) : (
                <form
                  className="flex flex-wrap items-center gap-2"
                  onSubmit={(e) => {
                    e.preventDefault()
                    if (!dateDraft) return
                    if (dateDraft === m.meeting_date) setDateDraft(null)
                    else changeDate.mutate(dateDraft)
                  }}
                >
                  <input
                    type="date"
                    value={dateDraft}
                    onChange={(e) => setDateDraft(e.target.value)}
                    aria-label="Ngày họp mới"
                    required
                    className={`${FIELD} px-2 py-1`}
                  />
                  <Button size="sm" type="submit" disabled={changeDate.isPending || !dateDraft}>
                    Lưu
                  </Button>
                  <Button size="sm" variant="ghost" type="button" onClick={() => setDateDraft(null)}>
                    Hủy
                  </Button>
                </form>
              )}
              {dateNotice && <p className="text-xs text-emerald-700">{dateNotice}</p>}
              {m.source_type !== 'text' &&
                !processing &&
                m.status !== 'failed' &&
                m.status !== 'uploaded' &&
                (m.has_audio || m.tracks.some((t) => t.has_audio)) && (
                  <button
                    type="button"
                    disabled={retry.isPending}
                    className="text-sm text-slate-600 hover:underline disabled:cursor-not-allowed disabled:opacity-50"
                    onClick={() =>
                      confirm('Chạy lại nhận dạng giọng nói? Các chỉnh sửa tay trên bản ghi sẽ bị thay thế.') && retry.mutate()
                    }
                  >
                    Nhận dạng lại
                  </button>
                )}
              <button
                type="button"
                disabled={remove.isPending}
                className="text-sm text-rose-600 hover:underline disabled:cursor-not-allowed disabled:opacity-50"
                onClick={() => confirm(`Xóa cuộc họp “${m.title}” và file ghi âm?`) && remove.mutate()}
              >
                Xóa cuộc họp
              </button>
              <ErrorText>{manageError && errorMessage(manageError)}</ErrorText>
            </div>
          )}
        </aside>
      </div>
    </div>
  )
}
