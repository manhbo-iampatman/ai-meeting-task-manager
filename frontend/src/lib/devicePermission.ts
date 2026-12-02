import { useEffect, useState } from 'react'

/**
 * Quyền dùng mic / camera của trình duyệt.
 *
 * Người dùng bấm "Chặn" khi trình duyệt hỏi → trình duyệt NHỚ lựa chọn đó cho trang web và không hỏi lại
 * nữa: mọi lần bật mic sau đều thất bại ngay (lỗi `NotAllowedError`). Trang web KHÔNG tự mở lại được —
 * người dùng phải tự vào cài đặt của trình duyệt cho phép lại. Vì vậy MeetFlow phải:
 *   1. nhận ra tình huống này (hỏi `navigator.permissions` + bắt lỗi khi bật mic),
 *   2. chỉ đúng chỗ bấm trên thiết bị của người dùng (`deviceHelpSteps`).
 */
export type PermissionState = 'granted' | 'denied' | 'prompt' | 'unknown'

export function isPermissionDenied(err: unknown): boolean {
  const e = err as { name?: string; message?: string } | null
  if (!e) return false
  return e.name === 'NotAllowedError' || e.name === 'PermissionDeniedError' || /permission denied|not allowed/i.test(e.message ?? '')
}

/** Theo dõi quyền mic / camera; tự cập nhật khi người dùng đổi trong cài đặt trình duyệt (nếu trình duyệt báo). */
export function useDevicePermission(kind: 'microphone' | 'camera'): PermissionState {
  const [state, setState] = useState<PermissionState>('unknown')
  useEffect(() => {
    if (!navigator.permissions?.query) return
    let status: PermissionStatus | null = null
    let cancelled = false
    const update = () => {
      if (!cancelled && status) setState(status.state as PermissionState)
    }
    try {
      navigator.permissions
        .query({ name: kind as PermissionName })
        .then((s) => {
          if (cancelled) return
          status = s
          update()
          s.addEventListener('change', update)
        })
        .catch(() => {})
    } catch {
      // Trình duyệt không hỗ trợ hỏi quyền này (vd. Firefox cũ với camera) → chỉ dựa vào lỗi khi bật
    }
    return () => {
      cancelled = true
      status?.removeEventListener('change', update)
    }
  }, [kind])
  return state
}

export type DevicePlatform = 'ios' | 'android' | 'desktop'

export function detectPlatform(): DevicePlatform {
  const ua = navigator.userAgent
  // iPadOS 13+ báo là "Macintosh" nhưng có màn hình cảm ứng
  if (/iPhone|iPad|iPod/i.test(ua) || (/Macintosh/i.test(ua) && navigator.maxTouchPoints > 1)) return 'ios'
  if (/Android/i.test(ua)) return 'android'
  return 'desktop'
}

/** Các bước bật lại quyền, viết theo đúng thiết bị đang dùng. */
export function deviceHelpSteps(device: 'micro' | 'camera', platform: DevicePlatform = detectPlatform()): string[] {
  const name = device === 'micro' ? 'Micro' : 'Máy ảnh (Camera)'
  if (platform === 'ios') {
    return [
      'Bấm nút "aA" (hoặc biểu tượng trang) ở thanh địa chỉ Safari.',
      'Chọn "Cài đặt trang web".',
      `Ở mục ${name}, chọn "Cho phép".`,
      'Bấm "Tải lại trang" bên dưới.',
    ]
  }
  if (platform === 'android') {
    // Chrome Android bản mới không còn 🔒: chỗ đó là biểu tượng "hai thanh trượt" (thông tin trang), và thanh
    // địa chỉ tự ẩn khi cuộn → chỉ thêm đường vào từ menu ⋮, luôn có (người dùng thử thật 02/12 không tìm thấy 🔒)
    const setting = device === 'micro' ? 'Micrô' : 'Máy ảnh'
    return [
      'Vuốt trang xuống một chút cho hiện thanh địa chỉ, rồi bấm biểu tượng ngay bên trái địa chỉ trang (hình hai thanh trượt, 🔒 hoặc ⓘ).',
      `Ở mục "Quyền", bật ${setting} (hoặc chọn ${setting} → "Cho phép").`,
      `Không thấy biểu tượng đó: bấm ⋮ ở góc trên bên phải Chrome → Cài đặt → Cài đặt trang web → ${setting} → chọn trang MeetFlow trong mục "Bị chặn" → "Cho phép".`,
      'Bấm "Tải lại trang" bên dưới.',
    ]
  }
  return [
    'Bấm biểu tượng 🔒 (hoặc biểu tượng cài đặt trang) ở bên trái thanh địa chỉ.',
    `Ở dòng ${name}, chọn "Cho phép" (Allow).`,
    'Bấm "Tải lại trang" bên dưới. Nếu vẫn không được: kiểm tra quyền riêng tư của máy tính đã cho trình duyệt dùng thiết bị chưa (Windows: Cài đặt → Quyền riêng tư và bảo mật → Micro / Camera).',
  ]
}

/**
 * Trình duyệt đã CHO PHÉP MeetFlow nhưng vẫn bị từ chối → chính hệ điều hành đang chặn trình duyệt
 * (Windows / macOS có công tắc quyền riêng tư riêng cho từng ứng dụng).
 */
export const SYSTEM_BLOCKED_MESSAGE =
  'Máy tính đang chặn trình duyệt dùng micro / camera (trình duyệt đã cho phép MeetFlow). ' +
  'Windows: Cài đặt → Quyền riêng tư và bảo mật → Micro / Camera → bật cho trình duyệt. ' +
  'macOS: Cài đặt hệ thống → Quyền riêng tư & Bảo mật → Micro / Camera. Xong thì tải lại trang.'

/** Câu báo lỗi mở mic / camera bằng tiếng Việt (trừ lỗi bị chặn — lỗi đó có hộp hướng dẫn riêng). */
export function deviceErrorMessage(err: unknown): string {
  const e = err as { name?: string; message?: string } | null
  switch (e?.name) {
    case 'NotFoundError':
    case 'DevicesNotFoundError':
      return 'Không tìm thấy micro / camera nào trên máy. Cắm thiết bị vào rồi tải lại trang — bạn vẫn vào phòng được để nghe.'
    case 'NotReadableError':
    case 'TrackStartError':
      return 'Micro / camera đang bị ứng dụng khác dùng (Zoom, Google Meet, ghi âm…). Tắt ứng dụng đó rồi tải lại trang.'
    case 'OverconstrainedError':
      return 'Thiết bị đã chọn không còn kết nối. Chọn micro / camera khác ở mũi tên cạnh nút.'
    default:
      return `Không mở được micro / camera (${e?.name || e?.message || 'lỗi không rõ'}). Bạn vẫn vào phòng được, rồi bật lại sau.`
  }
}
