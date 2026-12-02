import { CameraOff, MicOff, RotateCw, X } from 'lucide-react'
import { deviceHelpSteps } from '../lib/devicePermission'

/**
 * Hướng dẫn bật lại quyền mic / camera khi trình duyệt đang CHẶN (người dùng đã bấm "Chặn" lúc được hỏi).
 * Dùng ở màn hình chờ (nền sáng) và trong phòng họp (hộp thoại nền tối).
 */
export function DeviceBlockedHelp({
  device,
  tone = 'light',
  extra,
}: {
  device: 'micro' | 'camera'
  tone?: 'light' | 'dark'
  extra?: string
}) {
  const Icon = device === 'micro' ? MicOff : CameraOff
  const box =
    tone === 'light'
      ? 'border border-amber-200 bg-amber-50 text-amber-900'
      : 'bg-amber-400/10 text-white ring-1 ring-amber-300/30'
  return (
    <div className={`rounded-xl px-3.5 py-3 text-sm ${box}`} role="alert">
      <p className="flex items-center gap-2 font-semibold">
        <Icon className={`size-4 shrink-0 ${tone === 'light' ? 'text-amber-700' : 'text-amber-300'}`} aria-hidden="true" />
        Trình duyệt đang chặn {device === 'micro' ? 'micro' : 'camera'} của MeetFlow
      </p>
      <p className={`mt-1 ${tone === 'light' ? 'text-amber-800' : 'text-white/80'}`}>
        {device === 'micro'
          ? 'Mọi người sẽ không nghe được bạn. Cách bật lại:'
          : 'Mọi người sẽ không thấy hình của bạn. Cách bật lại:'}
      </p>
      <ol className={`mt-1.5 list-decimal space-y-1 pl-5 ${tone === 'light' ? 'text-amber-900' : 'text-white/90'}`}>
        {deviceHelpSteps(device).map((s) => (
          <li key={s}>{s}</li>
        ))}
      </ol>
      {extra && <p className={`mt-2 ${tone === 'light' ? 'text-amber-800' : 'text-white/80'}`}>{extra}</p>}
      <button
        type="button"
        onClick={() => window.location.reload()}
        className={`mt-3 inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium transition ${
          tone === 'light' ? 'bg-amber-600 text-white hover:bg-amber-700' : 'bg-amber-400 text-black hover:bg-amber-300'
        }`}
      >
        <RotateCw className="size-4" aria-hidden="true" /> Tải lại trang
      </button>
    </div>
  )
}

/** Hộp thoại hướng dẫn trong phòng họp (nền tối). Đóng được; tải lại trang sẽ rời phòng rồi vào lại. */
export function DeviceBlockedDialog({ device, onClose }: { device: 'micro' | 'camera'; onClose: () => void }) {
  return (
    <div className="fixed inset-0 z-[62] flex animate-fade items-center justify-center bg-black/60 p-4" onClick={onClose}>
      <div className="relative w-full max-w-md animate-pop rounded-2xl bg-[var(--room-panel,#171d29)] p-5 text-white shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <button
          type="button"
          onClick={onClose}
          className="absolute top-3 right-3 flex size-8 items-center justify-center rounded-full text-white/70 transition hover:bg-white/10 hover:text-white"
          aria-label="Đóng"
        >
          <X className="size-4" aria-hidden="true" />
        </button>
        <DeviceBlockedHelp
          device={device}
          tone="dark"
          extra="Nhiều trình duyệt không cần tải lại: cho phép xong là bấm Bật mic / Bật camera được ngay. Nếu vẫn không được thì tải lại trang — bạn sẽ về màn hình chờ, bấm Vào phòng để vào lại."
        />
      </div>
    </div>
  )
}
