/**
 * Quản lý một `AudioContext` dùng chung cho luồng thu âm phòng họp trực tuyến.
 *
 * Safari trên iOS và Chrome trên Android chặn tự chạy âm thanh: nếu `new AudioContext()` hoặc
 * `ctx.resume()` chỉ được gọi trong `useEffect` SAU khi đã chờ mạng (`await joinRoom(...)`), trình duyệt
 * không còn coi đó là thao tác chạm của người dùng và giữ `AudioContext` ở trạng thái `suspended` →
 * `MediaStreamDestination` xuất ra luồng câm.
 *
 * Giải pháp: gọi `unlockRecordingAudioContext()` NGAY ĐỒNG BỘ đầu sự kiện `onClick` / `onSubmit`
 * (bấm "Vào phòng", bấm "Bắt đầu ghi âm") trước mọi lời gọi mạng, rồi tái sử dụng chính context đó
 * trong `useRoomRecorder` mà không đóng (`close()`) khi rời phòng.
 */

let sharedAudioContext: AudioContext | null = null

function getAudioContextConstructor(): typeof AudioContext | null {
  if (typeof window === 'undefined') return null
  return (
    window.AudioContext ??
    (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext ??
    null
  )
}

/**
 * Khởi tạo (nếu chưa có) và mở khóa ngay đồng bộ `AudioContext` dùng chung bên trong thao tác click/tap.
 */
export function unlockRecordingAudioContext(): AudioContext | null {
  const Ctor = getAudioContextConstructor()
  if (!Ctor) return null
  try {
    if (!sharedAudioContext || sharedAudioContext.state === 'closed') {
      sharedAudioContext = new Ctor()
    }
    const ctx = sharedAudioContext
    void ctx.resume().catch(() => {})
    if (ctx.state !== 'running') {
      // Phát 1 mẫu xung lặng ngắn ngay trong thao tác chạm để đánh thức hẳn luồng Web Audio trên Safari iOS
      const buf = ctx.createBuffer(1, 1, 22050)
      const src = ctx.createBufferSource()
      src.buffer = buf
      src.connect(ctx.destination)
      src.start(0)
    }
    return ctx
  } catch {
    return sharedAudioContext
  }
}

/**
 * Lấy `AudioContext` dùng chung đã mở khóa cho `useRoomRecorder` (tự khôi phục nếu đang `suspended` hoặc `interrupted`).
 */
export function getRecordingAudioContext(): AudioContext | null {
  const Ctor = getAudioContextConstructor()
  if (!Ctor) return null
  try {
    if (!sharedAudioContext || sharedAudioContext.state === 'closed') {
      sharedAudioContext = new Ctor()
    }
    if (sharedAudioContext.state !== 'running') {
      void sharedAudioContext.resume().catch(() => {})
    }
    return sharedAudioContext
  } catch {
    return null
  }
}
