import { useEffect, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams, type NavigateFunction } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { PreJoin, type LocalUserChoices } from '@livekit/components-react'
import '@livekit/components-styles'
import { ArrowLeft, ArrowRight, AudioLines, Video } from 'lucide-react'
import { getOpenRoom, getRoom, getWorkspace, joinRoom, openRoom } from '../api/endpoints'
import { DeviceBlockedHelp } from '../components/DeviceBlockedHelp'
import { Button, ErrorText, PageNotice, Spinner } from '../components/ui'
import { unlockRecordingAudioContext } from '../lib/audioUnlock'
import { SYSTEM_BLOCKED_MESSAGE, deviceErrorMessage, isPermissionDenied, useDevicePermission } from '../lib/devicePermission'
import { hasUnsentAudio } from '../lib/roomTrackUploader'
import { errorMessage } from '../lib/utils'
import { useAuth } from '../stores/auth'
import { CALL_REMOVED_TEXT, useCall, type CallSession } from '../stores/call'

/**
 * Vào cuộc họp (phương án B): giao vé cho `CallHost` (cuộc họp sống ở cấp ứng dụng) và đặt lịch sử trình
 * duyệt sao cho nút / cử chỉ Quay lại đưa về TRANG NHÓM → cuộc họp thu nhỏ, không thoát khỏi MeetFlow.
 *
 * Trang phòng là trang ĐẦU TIÊN mở trong tab (bấm link mời từ Zalo, mở sau khi đăng nhập…) thì phía sau
 * không có trang MeetFlow nào → chèn trang nhóm vào phía sau rồi mới tới phòng.
 */
function enterCall(navigate: NavigateFunction, session: CallSession) {
  const roomUrl = `/room/${session.code}`
  // Đổi địa chỉ sang `/room/<mã>` trước để màn hình chờ (`PreJoin`) gỡ ra và nhả mic trước khi `LiveKitRoom` mở mic mới
  const idx = (window.history.state as { idx?: number } | null)?.idx ?? 0
  if (idx === 0) {
    navigate(`/workspaces/${session.room.workspace_id}`, { replace: true })
    navigate(roomUrl)
  } else if (window.location.pathname !== roomUrl) {
    navigate(roomUrl, { replace: true }) // /room/new → địa chỉ thật của phòng (thay chỗ, không thêm bước)
  }
  useCall.getState().start(session)
}

/** Nhận diện các driver micro ảo trên Windows thường phát ra tín hiệu câm (0 dB) khi không stream. */
const VIRTUAL_MIC_RE = /steam streaming|stereo mix|vb-audio|virtual audio|cable output|voicemeeter/i

type PreferredMic = { virtualDeviceIds: string[]; realDeviceId: string }

/** Đang họp ở phòng khác → chưa cho vào phòng này (mỗi lúc chỉ họp một phòng). */
function OtherCallNotice({ other }: { other: CallSession }) {
  return (
    <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">
      Bạn đang ở trong cuộc họp <b>{other.room.title}</b> (nhóm {other.room.workspace_name}). Mỗi lúc chỉ họp được một
      phòng — rời cuộc họp đó (ô nhỏ ở góc màn hình) rồi mới vào phòng này.
    </p>
  )
}

/** Sau khi phòng kết thúc: chờ gửi nốt ghi âm của mình, rồi dẫn tới cuộc họp (nếu buổi họp có ghi âm). */
function EndedView({ code, kicked }: { code: string; kicked: boolean }) {
  const [unsent, setUnsent] = useState(hasUnsentAudio())
  useEffect(() => {
    const t = window.setInterval(() => setUnsent(hasUnsentAudio()), 500)
    return () => window.clearInterval(t)
  }, [])
  const { data: room } = useQuery({
    queryKey: ['room-info', code],
    queryFn: () => getRoom(code),
    // Phòng vừa đóng: hỏi lại vài giây một lần tới khi biết buổi họp có sinh ra cuộc họp không
    refetchInterval: (q) => (q.state.data?.status === 'ended' ? false : 2000),
  })
  const recorded = room ? room.recording !== 'idle' : false

  return (
    <div className="mx-auto max-w-md px-4 py-16 text-center">
      <div className="glass mx-auto flex size-16 items-center justify-center rounded-2xl border">
        <Video className="size-8 text-brand-600" aria-hidden="true" />
      </div>
      <h1 className="mt-3 text-xl font-bold">{kicked || room?.status === 'ended' ? 'Buổi họp đã kết thúc' : 'Bạn đã rời phòng'}</h1>
      {room && <p className="mt-1 text-sm text-slate-500">{room.title}</p>}

      {unsent && (
        <p className="mt-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">
          Đang gửi nốt ghi âm của bạn lên máy chủ… <b>đừng đóng tab này.</b>
        </p>
      )}
      {room?.status === 'ended' && !recorded && (
        <p className="mt-4 text-sm text-slate-600">Buổi họp này không ghi âm nên không có bản ghi và biên bản.</p>
      )}
      {room?.status === 'ended' && recorded && (
        <p className="mt-4 text-sm text-slate-600">
          Ghi âm của mọi người đang được chuyển thành bản ghi có tên người nói. Sau đó chủ phòng bấm tóm tắt để AI tách đầu việc.
        </p>
      )}

      <div className="mt-6 flex flex-col items-center gap-2">
        {room?.meeting_id && (
          <Link to={`/meetings/${room.meeting_id}`}>
            <Button>
              Xem cuộc họp & bản ghi <ArrowRight aria-hidden="true" />
            </Button>
          </Link>
        )}
        {room?.status === 'open' && (
          <Button variant="secondary" onClick={() => useCall.getState().clearEnded()}>
            Vào lại phòng
          </Button>
        )}
        {room && (
          <Link to={`/workspaces/${room.workspace_id}`} className="text-sm text-brand-600 hover:underline">
            Về trang nhóm
          </Link>
        )}
      </div>
    </div>
  )
}

/** Màn hình chờ dùng chung: xem trước, chọn mic / cam rồi bấm "Vào phòng". */
function Lobby({
  backTo,
  backLabel,
  title,
  subtitle,
  notices,
  pending,
  blocked = false,
  error,
  onDeviceError,
  onSubmit,
}: {
  backTo: string
  backLabel: string
  title: string
  subtitle: ReactNode
  notices?: ReactNode
  pending: boolean
  /** chưa được vào (đang họp ở phòng khác) → khóa nút "Vào phòng" */
  blocked?: boolean
  error: string
  onDeviceError: (message: string) => void
  onSubmit: (choices: LocalUserChoices) => void
}) {
  const me = useAuth((s) => s.user)!
  const noiseSuppression = useCall((s) => s.noiseSuppression)
  const setNoiseSuppression = useCall((s) => s.setNoiseSuppression)
  const [preferredMic, setPreferredMic] = useState<PreferredMic | null>(null)
  const insecureContext = typeof window !== 'undefined' && !window.isSecureContext

  // ---- Trình duyệt đang CHẶN mic / camera (người dùng đã bấm "Chặn") → chỉ chỗ bật lại ----
  const micPerm = useDevicePermission('microphone')
  const camPerm = useDevicePermission('camera')
  const [micDeniedErr, setMicDeniedErr] = useState(false) // trình duyệt không hỏi được quyền → dựa vào lỗi
  const [camDeniedErr, setCamDeniedErr] = useState(false)
  // Mic bật sẵn nên bị chặn là báo ngay; camera tắt sẵn nên chỉ báo khi người dùng thử bật mà bị chặn
  const micBlocked = !insecureContext && (micPerm === 'denied' || (micPerm !== 'granted' && micDeniedErr))
  const camBlocked = !insecureContext && camDeniedErr && camPerm !== 'granted'
  const onPreviewError = (e: Error) => {
    if (isPermissionDenied(e) && (micPerm === 'granted' || camPerm === 'granted') && micPerm !== 'denied' && camPerm !== 'denied') {
      // Trình duyệt đã cho phép mà vẫn bị từ chối → hệ điều hành đang chặn trình duyệt
      onDeviceError(SYSTEM_BLOCKED_MESSAGE)
      return
    }
    if (isPermissionDenied(e)) {
      // Lỗi không nói rõ thiết bị nào → hỏi trình duyệt; không hỏi được thì đoán là mic (mặc định bật)
      if (camPerm === 'denied' && micPerm !== 'denied') setCamDeniedErr(true)
      else setMicDeniedErr(true)
      onDeviceError('')
      return
    }
    onDeviceError(deviceErrorMessage(e))
  }

  useEffect(() => {
    // Tải trước gói giao diện phòng họp trong lúc người dùng xem trước mic / cam ở màn hình chờ
    void import('../components/room/ActiveCall')
  }, [])

  useEffect(() => {
    const media = navigator.mediaDevices
    if (!media?.enumerateDevices) return
    let cancelled = false
    let pollTimer: number | null = null
    let permStatus: PermissionStatus | null = null

    const stopPolling = () => {
      if (pollTimer !== null) {
        window.clearInterval(pollTimer)
        pollTimer = null
      }
    }

    const checkDevices = () => {
      void media
        .enumerateDevices()
        .then((devices) => {
          if (cancelled) return
          const inputs = devices.filter((d) => d.kind === 'audioinput' && d.label)
          if (inputs.length === 0) return
          // Đã thấy tên micro (người dùng đã cấp quyền) → dừng hỏi định kỳ, chỉ theo dõi khi cắm/rút thiết bị
          stopPolling()
          const defaultDev = inputs.find((d) => d.deviceId === 'default') ?? inputs[0]
          if (defaultDev && VIRTUAL_MIC_RE.test(defaultDev.label)) {
            const real = inputs.find(
              (d) => d.deviceId !== 'default' && d.deviceId !== 'communications' && !VIRTUAL_MIC_RE.test(d.label),
            )
            if (real) {
              const virtualDeviceIds = inputs.filter((d) => VIRTUAL_MIC_RE.test(d.label)).map((d) => d.deviceId)
              setPreferredMic({
                virtualDeviceIds,
                realDeviceId: real.deviceId,
              })
              return
            }
          }
          setPreferredMic(null)
        })
        .catch(() => {})
    }

    checkDevices()
    pollTimer = window.setInterval(checkDevices, 1000)
    media.addEventListener?.('devicechange', checkDevices)

    if (navigator.permissions?.query) {
      try {
        void navigator.permissions
          .query({ name: 'microphone' as PermissionName })
          .then((status) => {
            if (cancelled) return
            permStatus = status
            status.addEventListener('change', checkDevices)
            if (status.state === 'granted') checkDevices()
          })
          .catch(() => {})
      } catch {
        // Một số trình duyệt không hỗ trợ truy vấn quyền microphone
      }
    }

    return () => {
      cancelled = true
      stopPolling()
      media.removeEventListener?.('devicechange', checkDevices)
      permStatus?.removeEventListener('change', checkDevices)
    }
  }, [])

  const handleSubmit = (choices: LocalUserChoices) => {
    // Mở khóa AudioContext NGAY ĐỒNG BỘ trong thao tác bấm "Vào phòng" (trước mọi await mạng)
    unlockRecordingAudioContext()
    // Nếu Windows đang đặt mic mặc định là mic ảo câm (vd. Steam Streaming Microphone) — kể cả khi PreJoin đã tự điền
    // mã hash riêng của mic ảo đó vào `choices.audioDeviceId` — tự chuyển sang mic vật lý thật (vd. Microphone Array).
    const isVirtualOrDefault =
      !choices.audioDeviceId ||
      choices.audioDeviceId === 'default' ||
      Boolean(preferredMic?.virtualDeviceIds.includes(choices.audioDeviceId))
    const resolvedChoices =
      choices.audioEnabled && isVirtualOrDefault && preferredMic
        ? { ...choices, audioDeviceId: preferredMic.realDeviceId }
        : choices
    // Đang bị chặn thì vào phòng với mic / camera TẮT → nút trong phòng hiện đúng trạng thái
    onSubmit({
      ...resolvedChoices,
      audioEnabled: resolvedChoices.audioEnabled && !micBlocked,
      videoEnabled: resolvedChoices.videoEnabled && !camBlocked,
    })
  }

  return (
    <div className="mx-auto w-full max-w-xl px-4 py-8">
      <Link to={backTo} className="text-sm text-slate-500 hover:underline">
        <ArrowLeft className="mr-1 inline size-4 align-[-3px]" aria-hidden="true" />
        {backLabel}
      </Link>
      <h1 className="mt-2 flex items-center gap-2.5 text-2xl font-bold tracking-tight">
        <Video className="size-7 shrink-0 text-brand-600" aria-hidden="true" />
        {title}
      </h1>
      <p className="mt-1 text-sm text-slate-500">
        {subtitle} · bạn vào với tên <b>{me.full_name}</b>
      </p>
      {notices}
      {insecureContext && (
        <p className="mt-3 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">
          Trình duyệt Chrome / Edge chặn micro trên kết nối HTTP không bảo mật (<code>{window.location.origin}</code>). Trên chính laptop này hãy mở{' '}
          <b>http://localhost:5173</b>, hoặc dùng HTTPS (<code>npm run dev:lan</code> / Ngrok).
        </p>
      )}
      <div
        data-lk-theme="default"
        className="mf-prejoin relative mt-4 rounded-2xl shadow-xl ring-1 ring-black/5 [&_.lk-device-menu]:z-50 [&_.lk-prejoin]:rounded-2xl [&_.lk-video-container]:overflow-hidden [&_.lk-video-container]:rounded-t-2xl"
      >
        <PreJoin
          defaults={{ username: me.full_name, audioEnabled: true, videoEnabled: false }}
          persistUserChoices={false}
          joinLabel={pending ? 'Đang vào…' : 'Vào phòng'}
          micLabel="Micro"
          camLabel="Camera"
          userLabel="Tên"
          onValidate={() => !pending && !blocked}
          onSubmit={handleSubmit}
          onError={onPreviewError}
        />
      </div>
      {micBlocked && (
        <div className="mt-3">
          <DeviceBlockedHelp device="micro" extra="Bạn vẫn vào phòng được để nghe; mic sẽ tắt cho tới khi bạn cho phép lại." />
        </div>
      )}
      {camBlocked && (
        <div className="mt-3">
          <DeviceBlockedHelp device="camera" />
        </div>
      )}
      <div className="glass mt-3 flex items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5 text-sm font-medium text-slate-800">
            <AudioLines className="size-4 shrink-0 text-brand-600" aria-hidden="true" />
            <span>Khử ồn mạnh</span>
            <span
              className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                noiseSuppression ? 'bg-brand-100 text-brand-700' : 'bg-slate-100 text-slate-600'
              }`}
            >
              {noiseSuppression ? 'Đang bật' : 'Mặc định tắt'}
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-500">
            Tắt khi đeo tai nghe để giữ rõ phụ âm tiếng Việt không bị đục tiếng. Bật nếu ngồi chỗ ồn hoặc quạt to.
          </p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={noiseSuppression}
          aria-label="Khử ồn mạnh"
          onClick={() => setNoiseSuppression(!noiseSuppression)}
          className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full transition-colors ${
            noiseSuppression ? 'bg-brand-500' : 'bg-slate-300'
          }`}
        >
          <span
            aria-hidden="true"
            className={`inline-block size-5 rounded-full bg-white shadow-sm transition-transform ${
              noiseSuppression ? 'translate-x-5' : 'translate-x-0.5'
            }`}
          />
        </button>
      </div>
      <div className="mt-2">
        <ErrorText>{error}</ErrorText>
      </div>
      <p className="mt-3 text-xs text-slate-500">
        {micBlocked ? 'Camera tắt sẵn' : 'Mic bật sẵn, camera tắt sẵn'} — đổi ngay ở trên nếu muốn. Nên đeo tai nghe để mic không thu lại tiếng người khác.
      </p>
    </div>
  )
}

/**
 * Màn hình chờ của phòng CHƯA TỒN TẠI (/room/new?ws=<id nhóm>).
 *
 * Bấm "📹 Online Meeting" trên trang nhóm chỉ đưa tới đây — CHƯA tạo phòng. Phòng chỉ được tạo khi
 * bấm "Vào phòng". Nhờ vậy bấm nhầm rồi quay lại không để lại "phòng ma" làm người khác thấy nút
 * "Tham gia phòng" trong khi chẳng có ai họp.
 */
function NewRoomLobby() {
  const [params] = useSearchParams()
  const workspaceId = Number(params.get('ws'))
  const navigate = useNavigate()
  const qc = useQueryClient()
  const valid = Number.isInteger(workspaceId) && workspaceId > 0
  const { data: ws, error } = useQuery({
    queryKey: ['workspace', workspaceId],
    queryFn: () => getWorkspace(workspaceId),
    enabled: valid,
    retry: false,
  })
  const { data: existing, isFetchedAfterMount: checked } = useQuery({
    queryKey: ['room', workspaceId],
    queryFn: () => getOpenRoom(workspaceId),
    enabled: valid,
  })
  const [message, setMessage] = useState('')
  const active = useCall((s) => s.session)

  const create = useMutation({
    // Lúc này mới tạo phòng (người bấm là chủ phòng) rồi lấy vé vào luôn
    mutationFn: async (choices: LocalUserChoices) => {
      const room = await openRoom(workspaceId)
      const res = await joinRoom(room.code)
      return { res, choices }
    },
    onSuccess: ({ res, choices }) => {
      qc.setQueryData(['room-info', res.room.code], res.room)
      qc.invalidateQueries({ queryKey: ['room', workspaceId] })
      // Vào thẳng phòng vừa mở (không phải qua màn hình chờ lần nữa), địa chỉ đổi sang /room/<mã>
      enterCall(navigate, {
        code: res.room.code,
        token: res.token,
        livekitUrl: res.livekit_url,
        choices,
        room: res.room,
        noiseSuppression: useCall.getState().noiseSuppression,
      })
    },
    onError: (e) => setMessage(errorMessage(e)),
  })

  // Trong lúc mình còn ở màn hình chờ, người khác đã mở phòng → chuyển sang phòng đó (mỗi nhóm một phòng)
  const busy = create.isPending || create.isSuccess
  // (`checked`: chỉ tin kết quả vừa hỏi lại máy chủ, không tin bản lưu tạm có thể là phòng đã kết thúc)
  useEffect(() => {
    if (existing && checked && !busy) navigate(`/room/${existing.code}`, { replace: true })
  }, [existing, checked, busy, navigate])

  if (create.isSuccess && active) return null

  if (!valid || error) {
    return (
      <div className="mx-auto max-w-md px-4 py-16 text-center">
        <p className="text-rose-600">{errorMessage(error, 'Không tìm thấy nhóm để mở phòng họp')}</p>
        <Link to="/" className="mt-4 inline-block text-sm text-brand-600 hover:underline">
          Về trang nhóm
        </Link>
      </div>
    )
  }
  if (!ws) return <Spinner text="Đang chuẩn bị phòng họp…" />

  return (
    <Lobby
      backTo={`/workspaces/${workspaceId}`}
      backLabel="Về trang nhóm"
      title="Online Meeting mới"
      subtitle={
        <>
          Nhóm <b>{ws.name}</b> · bạn sẽ là chủ phòng
        </>
      }
      notices={
        <>
          {active && <OtherCallNotice other={active} />}
          <p className="mt-3 rounded-lg bg-slate-100 px-3 py-2 text-sm text-slate-600">
            Phòng chỉ được mở khi bạn bấm <b>“Vào phòng”</b>. Quay lại lúc này thì không có phòng nào được tạo.
          </p>
        </>
      }
      pending={busy}
      blocked={Boolean(active)}
      error={message}
      onDeviceError={setMessage}
      onSubmit={(choices) => create.mutate(choices)}
    />
  )
}

/** Phòng đã tồn tại: màn hình chờ → trong phòng (do `CallHost` vẽ) → sau khi rời / kết thúc. */
function ExistingRoom({ code }: { code: string }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { data: room, isLoading, error } = useQuery({ queryKey: ['room-info', code], queryFn: () => getRoom(code), retry: false })
  const active = useCall((s) => s.session)
  // Cuộc họp ở phòng này vừa kết thúc / mình rời / rớt mạng (CallHost ghi lại)
  const ended = useCall((s) => (s.ended?.code === code ? s.ended : null))
  const after = ended?.reason ?? null
  const [joinError, setJoinError] = useState('')

  const join = useMutation({
    mutationFn: (choices: LocalUserChoices) => joinRoom(code).then((res) => ({ res, choices })),
    onSuccess: ({ res, choices }) => {
      setJoinError('')
      qc.setQueryData(['room-info', code], res.room)
      if (res.joined_workspace) qc.invalidateQueries({ queryKey: ['workspaces'] })
      enterCall(navigate, {
        code,
        token: res.token,
        livekitUrl: res.livekit_url,
        choices,
        room: res.room,
        noiseSuppression: useCall.getState().noiseSuppression,
      })
    },
    onError: (e) => {
      setJoinError(errorMessage(e))
      qc.invalidateQueries({ queryKey: ['room-info', code] })
    },
  })

  // Đang họp ở chính phòng này → CallHost đang vẽ cuộc họp toàn màn hình đè lên trang, ở đây không cần gì
  if (active?.code === code) return null

  if (isLoading) return <Spinner text="Đang mở phòng họp…" />
  if (error || !room) {
    return (
      <div className="mx-auto max-w-md px-4 py-16 text-center">
        <p className="text-rose-600">{errorMessage(error, 'Link phòng họp không đúng')}</p>
        <Link to="/" className="mt-4 inline-block text-sm text-brand-600 hover:underline">
          Về trang nhóm
        </Link>
      </div>
    )
  }

  if (room.status === 'ended' || after === 'ended' || after === 'left') {
    return <EndedView code={code} kicked={after === 'ended'} />
  }

  // Vừa bị đưa ra khỏi phòng vì không còn ở trong nhóm, hoặc đã bị trưởng nhóm xóa khỏi nhóm mà chưa được mời
  // lại (máy chủ báo `blocked`) → KHÔNG hiện màn hình chờ: bấm "Vào phòng" đằng nào cũng bị từ chối, và màn
  // hình chờ còn hỏi quyền micro vô ích. Được mời lại bằng email rồi thì `blocked` tắt, màn hình chờ hiện lại.
  if (after === 'removed' || room.blocked) {
    return (
      <PageNotice>
        {after === 'removed' ? CALL_REMOVED_TEXT : 'Bạn đã bị xóa khỏi nhóm này nên không vào được phòng họp.'}
      </PageNotice>
    )
  }

  const other = active && active.code !== code ? active : null

  // Màn hình chờ
  return (
    <Lobby
      backTo={room.is_member ? `/workspaces/${room.workspace_id}` : '/'}
      backLabel={room.is_member ? 'Về trang nhóm' : 'Trang chủ'}
      title={room.title}
      subtitle={
        <>
          Nhóm <b>{room.workspace_name}</b>
          {room.host && <> · chủ phòng {room.host.full_name}</>}
        </>
      }
      notices={
        <>
          {other && <OtherCallNotice other={other} />}
          {!room.is_member && (
            <p className="mt-3 rounded-lg bg-brand-50 px-3 py-2 text-sm text-brand-800">
              Bạn chưa ở trong nhóm <b>{room.workspace_name}</b>. Bấm “Vào phòng” là bạn được thêm vào nhóm để nhận việc sau buổi
              họp.
            </p>
          )}
          {room.recording === 'on' && (
            <p className="mt-3 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">
              <span className="mr-1.5 inline-block size-2 animate-pulse rounded-full bg-rose-600 align-middle" aria-hidden="true" />
              <b>Phòng đang được ghi âm</b> để làm biên bản. Lời nói của bạn sẽ được ghi lại khi mic bật.
            </p>
          )}
          {after === 'lost' && (
            <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">
              Bạn bị mất kết nối với phòng họp. Phần ghi âm đã có vẫn được giữ; bấm “Vào phòng” để vào lại.
            </p>
          )}
        </>
      }
      pending={join.isPending}
      blocked={Boolean(other)}
      error={joinError || ended?.message || ''}
      onDeviceError={setJoinError}
      onSubmit={(choices) => join.mutate(choices)}
    />
  )
}

/**
 * Trang phòng họp trực tuyến.
 *
 *   /room/new?ws=<nhóm>  bấm "📹 Online Meeting": màn hình chờ, CHƯA có phòng. Bấm "Vào phòng" mới tạo phòng.
 *   /room/<mã>           phòng đã có (bấm "Tham gia phòng" hoặc mở link mời):
 *        (chưa đăng nhập → đăng nhập / đăng ký rồi quay lại) → màn hình chờ → "Vào phòng": backend cấp VÉ
 *        (người chưa ở trong nhóm được tự thêm vào nhóm) → kết nối LiveKit
 */
export default function RoomPage() {
  const { code = '' } = useParams()
  return code === 'new' ? <NewRoomLobby /> : <ExistingRoom key={code} code={code} />
}
