import { useCallback, useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ConnectionStateToast,
  RoomAudioRenderer,
  StartAudio,
  useLocalParticipant,
  useParticipantAttribute,
  useParticipants,
  useRoomContext,
  useRoomInfo,
} from '@livekit/components-react'
import { RoomEvent, Track } from 'livekit-client'
import { Hand, MicOff } from 'lucide-react'
import { endRoom, getRoom, leaveRoom, startRoomRecording, stopRoomRecording } from '../../api/endpoints'
import type { RecordingState, Room } from '../../api/types'
import { useRoomRecorder } from '../../hooks/useRoomRecorder'
import { getRecordingAudioContext, unlockRecordingAudioContext } from '../../lib/audioUnlock'
import {
  SYSTEM_BLOCKED_MESSAGE,
  deviceErrorMessage,
  isPermissionDenied,
  useDevicePermission,
  type PermissionState,
} from '../../lib/devicePermission'
import { errorMessage } from '../../lib/utils'
import { useCall } from '../../stores/call'
import { DeviceBlockedDialog } from '../DeviceBlockedHelp'
import { Button } from '../ui'
import MeetingStage from './MeetingStage'
import MiniCall from './MiniCall'
import { DesktopControls, MobileControls, type ControlActions } from './RoomControls'
import { InfoPanel, PanelShell, PeoplePanel, type PanelKind } from './RoomPanels'
import { useIsNarrow } from './layout'

/** full: phủ cả màn hình (đang ở trang phòng họp) · mini: ô nhỏ nổi ở góc (đang xem trang khác) */
export type CallMode = 'full' | 'mini'

const RECORDING_RANK: Record<RecordingState, number> = { idle: 0, on: 1, stopped: 2 }

/** Trạng thái ghi âm của phòng mà LiveKit vừa báo (chủ phòng bật / dừng ghi → mọi người biết ngay). */
function recordingFromMetadata(metadata: string | undefined): RecordingState | null {
  if (!metadata) return null
  try {
    const r = (JSON.parse(metadata) as { recording?: RecordingState }).recording
    return r === 'idle' || r === 'on' || r === 'stopped' ? r : null
  } catch {
    return null
  }
}

/** Thông báo nhỏ nổi ở giữa phía trên (giơ tay, đổi chủ phòng, lỗi…), tự tắt sau vài giây. */
type Toast = { id: number; text: string; tone: 'info' | 'warn' | 'hand' }

/**
 * Bên trong phòng (đã kết nối LiveKit) — bố trí kiểu Google Meet, luôn nền tối.
 *
 * Thành phần này sống suốt cuộc họp, kể cả khi thu nhỏ: máy ghi âm, thông báo, giơ tay, hộp thoại rời
 * phòng… vẫn chạy; chỉ phần HIỂN THỊ đổi giữa toàn màn hình và ô nhỏ (`mode`).
 */
export default function LiveRoom({ initial, mode }: { initial: Room; mode: CallMode }) {
  const code = initial.code
  const qc = useQueryClient()
  const { data: room = initial } = useQuery({
    queryKey: ['room-info', code],
    queryFn: () => getRoom(code),
    initialData: initial,
    refetchInterval: 10000,
  })
  const { metadata } = useRoomInfo()
  const metaRecording = recordingFromMetadata(metadata)
  const recording =
    metaRecording && RECORDING_RANK[metaRecording] > RECORDING_RANK[room.recording] ? metaRecording : room.recording
  const participants = useParticipants()
  const { localParticipant, isScreenShareEnabled, isMicrophoneEnabled, isCameraEnabled } = useLocalParticipant()
  const lkRoom = useRoomContext()
  const narrow = useIsNarrow()
  const [panel, setPanel] = useState<PanelKind | null>(null)
  const [pinned, setPinned] = useState<string | null>(null)

  // ---- Thông báo nổi ----
  const [toasts, setToasts] = useState<Toast[]>([])
  const toastId = useRef(0)
  const pushToast = useCallback((text: string, tone: Toast['tone'] = 'info', ms = 6000) => {
    const id = ++toastId.current
    setToasts((t) => [...t.slice(-2), { id, text, tone }])
    window.setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), ms)
  }, [])

  // Đường tiếng mic hiện tại của mình. Lắng nghe trực tiếp sự kiện LiveKit để bắt ngay giây đầu, kèm setInterval dự phòng.
  const [micTrack, setMicTrack] = useState<MediaStreamTrack | undefined>()
  useEffect(() => {
    const read = () => setMicTrack(localParticipant.getTrackPublication(Track.Source.Microphone)?.track?.mediaStreamTrack)
    read()
    lkRoom.on(RoomEvent.LocalTrackPublished, read)
    lkRoom.on(RoomEvent.LocalTrackUnpublished, read)
    lkRoom.on(RoomEvent.TrackMuted, read)
    lkRoom.on(RoomEvent.TrackUnmuted, read)
    const t = window.setInterval(read, 1000)
    return () => {
      lkRoom.off(RoomEvent.LocalTrackPublished, read)
      lkRoom.off(RoomEvent.LocalTrackUnpublished, read)
      lkRoom.off(RoomEvent.TrackMuted, read)
      lkRoom.off(RoomEvent.TrackUnmuted, read)
      window.clearInterval(t)
    }
  }, [lkRoom, localParticipant])

  const noiseSuppression = useCall((s) => Boolean(s.session?.noiseSuppression ?? s.noiseSuppression))
  const setNoiseSuppression = useCall((s) => s.setNoiseSuppression)
  const initialNsRef = useRef(noiseSuppression)

  const applyMicNoiseSuppression = useCallback(
    (next: boolean) => {
      const audioTrack = localParticipant.getTrackPublication(Track.Source.Microphone)?.audioTrack
      const rawTrack = audioTrack?.mediaStreamTrack ?? micTrack
      if (audioTrack) {
        // `LocalAudioTrack.applyConstraints` tự gộp vào `this._constraints` nên giữ nguyên `deviceId`
        void audioTrack
          .applyConstraints({ echoCancellation: true, autoGainControl: true, noiseSuppression: next })
          .catch(() => {})
      } else if (rawTrack && rawTrack.readyState === 'live') {
        const deviceId = rawTrack.getSettings().deviceId
        void rawTrack
          .applyConstraints({
            ...(deviceId ? { deviceId } : {}),
            echoCancellation: true,
            autoGainControl: true,
            noiseSuppression: next,
          })
          .catch(() => {})
      }
    },
    [localParticipant, micTrack],
  )

  useEffect(() => {
    // Khi mới vào phòng, `ActiveCall` đã truyền `noiseSuppression` qua `audioCaptureDefaults`;
    // chỉ gọi `applyConstraints` (kèm `deviceId`) khi người dùng gạt đổi trạng thái trong buổi họp.
    if (noiseSuppression === initialNsRef.current) return
    applyMicNoiseSuppression(noiseSuppression)
  }, [noiseSuppression, applyMicNoiseSuppression])

  const toggleNoiseSuppression = () => {
    const next = !noiseSuppression
    initialNsRef.current = next
    setNoiseSuppression(next)
    applyMicNoiseSuppression(next)
    pushToast(
      next
        ? 'Đã bật Khử ồn mạnh (phù hợp khi ngồi chỗ ồn / quạt to)'
        : 'Đã tắt Khử ồn mạnh (giữ rõ phụ âm tiếng Việt khi đeo tai nghe)',
      'info',
      3500,
    )
  }

  // Cảnh báo khi mic trong phòng đang bật nhưng tín hiệu từ hệ điều hành hoàn toàn bằng 0 (0.000000)
  // — xảy ra khi Windows chọn nhầm mic ảo (Steam Streaming / Stereo Mix) hoặc mic laptop đang bị Mute (Fn+F9 / Sound Settings).
  const [micSilent, setMicSilent] = useState(false)
  useEffect(() => {
    if (!isMicrophoneEnabled || !micTrack || micTrack.readyState !== 'live') return
    const ctx = getRecordingAudioContext()
    if (!ctx) return
    const analyser = ctx.createAnalyser()
    analyser.fftSize = 512
    const buf = new Float32Array(analyser.fftSize)
    let src: MediaStreamAudioSourceNode | null = null
    try {
      src = ctx.createMediaStreamSource(new MediaStream([micTrack]))
      src.connect(analyser)
    } catch {
      return
    }
    let zeroTicks = 0
    const timer = window.setInterval(() => {
      if (ctx.state !== 'running') {
        if (ctx.state !== 'closed') void ctx.resume().catch(() => {})
        return
      }
      analyser.getFloatTimeDomainData(buf)
      let peak = 0
      for (let i = 0; i < buf.length; i++) {
        const v = Math.abs(buf[i])
        if (v > peak) peak = v
      }
      if (peak < 1e-6) {
        zeroTicks++
        if (zeroTicks >= 2) setMicSilent(true)
      } else {
        zeroTicks = 0
        setMicSilent(false)
      }
    }, 1000)
    return () => {
      window.clearInterval(timer)
      src?.disconnect()
      analyser.disconnect()
    }
  }, [micTrack, isMicrophoneEnabled])
  const showMicSilentWarning = isMicrophoneEnabled && Boolean(micTrack) && micSilent

  const recorder = useRoomRecorder(code, recording, micTrack)

  // ---- Trình duyệt CHẶN mic / camera (người dùng đã bấm "Chặn" khi được hỏi) ----
  // Trang web không tự mở lại được: chỉ có thể báo rõ + chỉ chỗ bấm. Nguồn tin: hỏi quyền của trình duyệt
  // (`useDevicePermission`), lỗi khi bấm Bật mic / camera (`onDeviceError`) và lỗi lúc vừa vào phòng (ActiveCall).
  const blocked = useCall((s) => s.blocked)
  const deviceHelp = useCall((s) => s.deviceHelp)
  const micPerm = useDevicePermission('microphone')
  const camPerm = useDevicePermission('camera')
  const prevPerm = useRef<{ mic: PermissionState; camera: PermissionState }>({ mic: 'unknown', camera: 'unknown' })
  useEffect(() => {
    const { setBlocked, openDeviceHelp, blocked: cur, deviceHelp: help } = useCall.getState()
    const check = (kind: 'mic' | 'camera', perm: PermissionState, allowedText: string) => {
      const prev = prevPerm.current[kind]
      prevPerm.current[kind] = perm
      if (perm === prev) return
      if (perm === 'denied') {
        setBlocked(kind, true)
        return
      }
      // Người dùng vừa ĐỔI từ "Chặn" sang cho phép trong cài đặt trình duyệt → chỉ báo, KHÔNG tự bật mic
      // (họ tự bấm khi sẵn sàng). Chỉ tính khi trước đó thật sự là "denied" để không báo nhầm lúc vừa vào phòng.
      if (cur[kind] && prev === 'denied' && (perm === 'granted' || perm === 'prompt')) {
        setBlocked(kind, false)
        if (help === kind) openDeviceHelp(null)
        pushToast(allowedText, 'info', 8000)
      }
    }
    check('mic', micPerm, 'Đã cho phép micro — bấm Bật mic khi bạn muốn nói')
    check('camera', camPerm, 'Đã cho phép camera — bấm Bật camera khi bạn muốn')
  }, [micPerm, camPerm, pushToast])
  // Bật được thật rồi (vd. trình duyệt không báo đổi quyền) → bỏ cờ chặn
  useEffect(() => {
    if (isMicrophoneEnabled) useCall.getState().setBlocked('mic', false)
  }, [isMicrophoneEnabled])
  useEffect(() => {
    if (isCameraEnabled) useCall.getState().setBlocked('camera', false)
  }, [isCameraEnabled])
  const onDeviceError = useCallback(
    (source: Track.Source, error: Error) => {
      if (source === Track.Source.ScreenShare) {
        // Bấm "Hủy" ở hộp chọn màn hình cũng báo NotAllowedError → không phải lỗi, im lặng
        if (!isPermissionDenied(error)) pushToast(`Không chia sẻ được màn hình: ${errorMessage(error)}`, 'warn', 8000)
        return
      }
      const kind = source === Track.Source.Camera ? 'camera' : 'mic'
      if (isPermissionDenied(error) && (kind === 'mic' ? micPerm : camPerm) === 'granted') {
        pushToast(SYSTEM_BLOCKED_MESSAGE, 'warn', 15000) // trình duyệt cho phép nhưng hệ điều hành chặn
        return
      }
      if (isPermissionDenied(error)) {
        useCall.getState().setBlocked(kind, true)
        useCall.getState().openDeviceHelp(kind)
      } else pushToast(deviceErrorMessage(error), 'warn', 9000)
    },
    [pushToast, micPerm, camPerm],
  )
  const openMicHelp = () => useCall.getState().openDeviceHelp('mic')

  const onDone = (r: Room) => qc.setQueryData(['room-info', code], r)
  const onFail = (e: unknown) => pushToast(errorMessage(e), 'warn', 8000)
  const start = useMutation({ mutationFn: () => startRoomRecording(code), onSuccess: onDone, onError: onFail })
  const stop = useMutation({ mutationFn: () => stopRoomRecording(code), onSuccess: onDone, onError: onFail })
  const end = useMutation({ mutationFn: () => endRoom(code), onSuccess: (r) => onDone(r.room), onError: onFail })

  const finishAsEnded = useCallback(
    (endedRoom: Room) => {
      qc.setQueryData(['room-info', code], endedRoom)
      qc.invalidateQueries({ queryKey: ['room', endedRoom.workspace_id] })
      if (useCall.getState().session?.code === code) {
        useCall.getState().finish({ code, title: endedRoom.title, reason: 'ended' })
      }
    },
    [qc, code],
  )

  // Phòng đã kết thúc ở backend (vd. end_room xong nhưng LiveKit delete_room lỗi) → rời phòng sạch sẽ
  useEffect(() => {
    if (room.status === 'ended') {
      finishAsEnded(room)
    }
  }, [room, finishAsEnded])

  // LiveKit báo thông tin phòng đổi (bật / dừng ghi, ĐỔI CHỦ PHÒNG) → hỏi lại backend xem mình có quyền gì
  useEffect(() => {
    qc.invalidateQueries({ queryKey: ['room-info', code] })
  }, [metadata, qc, code])

  // Báo cho mọi người khi quyền chủ phòng đổi chủ
  const lastHost = useRef(room.host?.id)
  useEffect(() => {
    const id = room.host?.id
    if (id === lastHost.current) return
    lastHost.current = id
    if (room.host) pushToast(room.is_host ? 'Bạn hiện là chủ phòng của buổi họp này.' : `${room.host.full_name} hiện là chủ phòng.`)
  }, [room.host, room.is_host, pushToast])

  // ---- Giơ tay: thuộc tính `hand` (= thời điểm giơ) của chính mình, mọi người đều thấy ----
  const myHand = useParticipantAttribute('hand', { participant: localParticipant })
  const toggleHand = () => {
    localParticipant
      .setAttributes({ hand: myHand ? '' : String(Date.now()) })
      .catch((e: unknown) => pushToast(`Không giơ tay được: ${errorMessage(e)}`, 'warn'))
  }
  useEffect(() => {
    const onAttrs = (changed: Record<string, string>, p: { isLocal: boolean; name?: string; identity: string }) => {
      if (!p.isLocal && changed.hand) pushToast(`${p.name || p.identity} đang giơ tay`, 'hand')
    }
    lkRoom.on(RoomEvent.ParticipantAttributesChanged, onAttrs)
    return () => {
      lkRoom.off(RoomEvent.ParticipantAttributesChanged, onAttrs)
    }
  }, [lkRoom, pushToast])
  const raisedCount = participants.filter((p) => p.attributes?.hand).length

  // Ghim người đã rời phòng → tự bỏ ghim
  const activePinned = pinned && participants.some((p) => pinned.startsWith(`${p.identity}:`)) ? pinned : null

  // ---- Ghi âm / kết thúc ----
  const startRecording = () => {
    // Mở khóa AudioContext NGAY ĐỒNG BỘ khi chủ phòng bấm nút "Bắt đầu ghi âm" (trước khi gọi API mạng)
    unlockRecordingAudioContext()
    start.mutate()
  }
  const stopRecording = () => confirm('Dừng ghi âm? Buổi họp này sẽ KHÔNG ghi lại được nữa.') && stop.mutate()
  const endForAll = () =>
    confirm(
      recording === 'idle'
        ? 'Kết thúc buổi họp cho mọi người? (Buổi này không ghi âm nên sẽ không có biên bản.)'
        : 'Kết thúc buổi họp cho mọi người? Ghi âm sẽ được chuyển thành bản ghi.',
    ) && end.mutate()

  // Rời phòng. Chủ phòng rời thì phải chọn: chỉ mình rời (nhượng quyền) hay kết thúc cho mọi người.
  const [leaveDialog, setLeaveDialog] = useState(false)
  const others = participants.filter((p) => !p.isLocal)
  const nextHost = [...others].sort((a, b) => (a.joinedAt?.getTime() ?? 0) - (b.joinedAt?.getTime() ?? 0))[0]
  const leaveOnly = useMutation({
    mutationFn: () => leaveRoom(code),
    onSuccess: (res) => {
      if (res.room.status === 'ended') {
        // Chủ phòng thực chất là người cuối cùng → kết thúc như phòng đã đóng để hiện link biên bản
        setLeaveDialog(false)
        finishAsEnded(res.room)
      } else {
        void lkRoom.disconnect()
      }
    },
    // Lỗi mạng thì vẫn rời: nếu backend chưa biết, sau 1 phút vắng nó tự nhượng quyền
    onError: () => void lkRoom.disconnect(),
  })
  const onLeave = () => {
    if (room.is_host) setLeaveDialog(true)
    else void lkRoom.disconnect()
  }

  const controls: ControlActions = {
    room,
    recording,
    noiseSuppression,
    onToggleNoiseSuppression: toggleNoiseSuppression,
    handRaised: Boolean(myHand),
    onToggleHand: toggleHand,
    onStartRecording: startRecording,
    onStopRecording: stopRecording,
    onEndForAll: endForAll,
    onLeave,
    busy: start.isPending || stop.isPending || end.isPending,
    panel,
    onPanel: setPanel,
    participantCount: participants.length,
    raisedCount,
    blocked,
    onDeviceError,
  }

  return (
    // Thứ tự các phần tử con giữ cố định giữa hai chế độ → đổi toàn màn hình ↔ ô nhỏ chỉ thay phần đầu,
    // phần phát tiếng (RoomAudioRenderer) không bị dựng lại nên tiếng không bị ngắt.
    <>
      {mode === 'full' ? (
        <div className="flex h-full min-h-0 flex-col">
          {/* Phía trên: trạng thái ghi âm (+ tên phòng trên điện thoại) */}
          <div className="flex shrink-0 items-center gap-2 px-3 pt-3 pb-1 text-white sm:px-4">
            {recording === 'on' && (
              <span
                className="flex items-center gap-1.5 rounded-full bg-rose-500/90 px-2.5 py-1 text-xs font-medium"
                title="Lời nói được ghi lại khi mic bật; tắt mic thì không ghi"
              >
                <span className="size-2 animate-pulse rounded-full bg-white" aria-hidden="true" /> Đang ghi âm
              </span>
            )}
            {recording === 'stopped' && <span className="rounded-full bg-white/15 px-2.5 py-1 text-xs">Đã dừng ghi âm</span>}
            {narrow && <span className="min-w-0 truncate text-sm font-medium text-white/90">{room.title}</span>}
            {recorder === 'error' && recording === 'on' && (
              <span className="ml-auto rounded-full bg-amber-400 px-2.5 py-1 text-xs font-medium text-black">
                Không ghi được mic của bạn — kiểm tra mạng hoặc dùng Chrome / Edge mới
              </span>
            )}
          </div>

          {blocked.mic && (
            <div
              className={`mx-3 mb-1 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl px-3 py-1.5 text-xs font-medium sm:mx-4 ${
                recording === 'on' ? 'bg-amber-400 text-black' : 'bg-white/10 text-white'
              }`}
              role="alert"
            >
              <span className="flex min-w-0 items-center gap-1.5">
                <MicOff className="size-4 shrink-0" aria-hidden="true" />
                {recording === 'on'
                  ? 'Phòng đang ghi âm nhưng trình duyệt đang chặn micro của bạn — lời bạn nói sẽ KHÔNG được ghi lại.'
                  : 'Trình duyệt đang chặn micro của bạn — mọi người không nghe được bạn.'}
              </span>
              <button
                type="button"
                onClick={openMicHelp}
                className={`shrink-0 rounded-full px-2.5 py-0.5 font-semibold underline-offset-2 transition hover:underline ${
                  recording === 'on' ? 'bg-black/10' : 'bg-white/15'
                }`}
              >
                Cách bật lại
              </button>
            </div>
          )}

          {showMicSilentWarning && (
            <div className="mx-3 mb-1 rounded-xl bg-amber-400 px-3 py-1.5 text-xs font-medium text-black sm:mx-4">
              Mic{micTrack?.label ? ` “${micTrack.label}”` : ''} đang bật nhưng không có tín hiệu âm thanh — hãy kiểm tra phím tắt mic trên bàn phím laptop (Fn+F9 / Fn+F4), bật tiếng mic trong Windows Sound Settings, hoặc bấm mũi tên ⌃ cạnh nút Mic để đổi sang Microphone Array.
            </div>
          )}

          {/* Đang chia sẻ màn hình (như Meet: nhắc + nút dừng) */}
          {isScreenShareEnabled && (
            <div className="mx-auto mb-1 flex items-center gap-3 rounded-full bg-brand-500 px-4 py-1.5 text-sm text-white shadow-lg">
              Bạn đang chia sẻ màn hình
              <button
                type="button"
                className="rounded-full bg-white/20 px-3 py-0.5 text-xs font-medium transition hover:bg-white/30"
                onClick={() => void localParticipant.setScreenShareEnabled(false)}
              >
                Dừng chia sẻ
              </button>
            </div>
          )}

          <div className="flex min-h-0 flex-1">
            <div className="min-h-0 min-w-0 flex-1 px-2 pb-2 sm:px-3">
              <MeetingStage pinned={activePinned} onPin={setPinned} narrow={narrow} />
            </div>
            {panel && (
              <PanelShell
                title={panel === 'people' ? `Người tham gia (${participants.length})` : 'Thông tin buổi họp'}
                narrow={narrow}
                onClose={() => setPanel(null)}
              >
                {panel === 'people' ? (
                  <PeoplePanel room={room} pinned={activePinned} onPin={setPinned} />
                ) : (
                  <InfoPanel room={room} recording={recording} />
                )}
              </PanelShell>
            )}
          </div>

          {narrow ? <MobileControls {...controls} /> : <DesktopControls {...controls} />}
        </div>
      ) : (
        <MiniCall
          room={room}
          recording={recording}
          recorderError={recorder === 'error' && recording === 'on'}
          narrow={narrow}
          onLeave={onLeave}
          micBlocked={blocked.mic}
          onDeviceError={onDeviceError}
        />
      )}

      {/* Thông báo nổi (cả khi thu nhỏ: ai giơ tay, đổi chủ phòng… vẫn báo) */}
      <div className={`pointer-events-none fixed inset-x-0 z-30 flex flex-col items-center gap-2 px-4 ${mode === 'full' ? 'top-14' : 'top-16'}`}>
        {toasts.map((t) => (
          <div
            key={t.id}
            role="status"
            className={`flex animate-pop items-center gap-2 rounded-full px-4 py-2 text-sm shadow-xl ${
              t.tone === 'warn' ? 'bg-amber-400 text-black' : 'bg-[var(--room-panel)] text-white'
            }`}
          >
            {t.tone === 'hand' && <Hand className="size-4 text-amber-400" aria-hidden="true" />}
            {t.text}
          </div>
        ))}
      </div>
      <div className="fixed top-3 left-1/2 z-[61] -translate-x-1/2">
        <StartAudio label="Bấm để nghe mọi người" />
      </div>

      {/* Chủ phòng bấm "Rời phòng": hỏi lại như Google Meet để không vô tình bỏ phòng treo */}
      {leaveDialog && (
        <div className="fixed inset-0 z-[61] flex animate-fade items-center justify-center bg-black/60 p-4" onClick={() => setLeaveDialog(false)}>
          <div className="w-full max-w-sm animate-pop rounded-2xl bg-[var(--room-panel)] p-5 text-slate-800 shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <h2 className="text-base font-semibold">Bạn là chủ phòng</h2>
            {others.length > 0 ? (
              <p className="mt-1 text-sm text-slate-600">
                Trong phòng còn {others.length} người. Bạn muốn chỉ mình rời đi, hay kết thúc buổi họp cho tất cả?
              </p>
            ) : (
              <p className="mt-1 text-sm text-slate-600">
                Bạn là người cuối cùng trong phòng. Rời phòng sẽ <b>kết thúc buổi họp</b>
                {recording !== 'idle' && ' và ghi âm sẽ được chuyển thành bản ghi'}.
              </p>
            )}
            <div className="mt-4 flex flex-col gap-2">
              {others.length > 0 && (
                <Button variant="secondary" disabled={leaveOnly.isPending || end.isPending} onClick={() => leaveOnly.mutate()}>
                  Chỉ mình tôi rời
                  {nextHost && <span className="font-normal text-slate-500"> — {nextHost.name || 'người kế tiếp'} thành chủ phòng</span>}
                </Button>
              )}
              <Button
                variant="danger"
                disabled={leaveOnly.isPending || end.isPending}
                onClick={() => end.mutate(undefined, { onSettled: () => setLeaveDialog(false) })}
              >
                {others.length > 0 ? 'Kết thúc cho mọi người' : 'Rời phòng và kết thúc buổi họp'}
              </Button>
              <Button variant="ghost" onClick={() => setLeaveDialog(false)}>
                Ở lại
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* Trình duyệt chặn mic / camera: chỉ đúng chỗ bấm để bật lại */}
      {deviceHelp && (
        <DeviceBlockedDialog device={deviceHelp === 'mic' ? 'micro' : 'camera'} onClose={() => useCall.getState().openDeviceHelp(null)} />
      )}

      <RoomAudioRenderer />
      <ConnectionStateToast />
    </>
  )
}
