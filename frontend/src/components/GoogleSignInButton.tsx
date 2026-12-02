import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { getAuthConfig, loginWithGoogle } from '../api/endpoints'
import type { TokenResponse } from '../api/types'
import { errorMessage } from '../lib/utils'

type TokenResponseGoogle = {
  access_token?: string
  error?: string
  error_description?: string
}

type TokenErrorGoogle = {
  type?: 'popup_closed' | 'popup_failed_to_open' | string
  message?: string
}

type GoogleTokenClient = {
  requestAccessToken: (overrideConfig?: { prompt?: string }) => void
}

type GoogleOAuth2Api = {
  initTokenClient: (cfg: {
    client_id: string
    scope: string
    callback: (res: TokenResponseGoogle) => void
    error_callback?: (err: TokenErrorGoogle) => void
  }) => GoogleTokenClient
}

declare global {
  interface Window {
    google?: {
      accounts?: {
        oauth2?: GoogleOAuth2Api
      }
    }
  }
}

const GSI_SRC = 'https://accounts.google.com/gsi/client'
let gsiPromise: Promise<void> | null = null

function loadGoogleScript(): Promise<void> {
  if (window.google?.accounts?.oauth2) return Promise.resolve()
  if (gsiPromise) return gsiPromise
  gsiPromise = new Promise<void>((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(`script[src="${GSI_SRC}"]`)
    if (existing) {
      existing.addEventListener('load', () => resolve(), { once: true })
      existing.addEventListener(
        'error',
        () => {
          existing.remove()
          gsiPromise = null
          reject(new Error('Không tải được thư viện Google'))
        },
        { once: true },
      )
      return
    }
    const s = document.createElement('script')
    s.src = GSI_SRC
    s.async = true
    s.defer = true
    s.onload = () => resolve()
    s.onerror = () => {
      s.remove()
      gsiPromise = null
      reject(new Error('Không tải được thư viện Google'))
    }
    document.head.appendChild(s)
  })
  return gsiPromise
}

/** Google OAuth chặn địa chỉ IP nội bộ (192.168.x.x, 10.x.x.x, 172.16–31.x.x) — chỉ cho phép localhost hoặc tên miền. */
function isPrivateLanIp(host: string): boolean {
  return /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(host)
}

/** Trình duyệt nhúng bên trong Zalo / Messenger / Instagram trên điện thoại bị Google chặn OAuth (`403 disallowed_useragent`). */
function isInAppWebView(): boolean {
  if (typeof navigator === 'undefined') return false
  return /\b(Zalo|FBAN|FBAV|Instagram|Line)\b/i.test(navigator.userAgent)
}

function GoogleLogo() {
  return (
    <svg className="size-[18px] shrink-0" viewBox="0 0 24 24" aria-hidden="true">
      <path
        fill="#4285F4"
        d="M23.49 12.27c0-.79-.07-1.54-.19-2.27H12v4.51h6.47c-.29 1.48-1.14 2.73-2.4 3.58v2.98h3.86c2.26-2.09 3.56-5.17 3.56-8.8z"
      />
      <path
        fill="#34A853"
        d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.86-2.98c-1.08.72-2.45 1.16-4.07 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.09C3.26 21.3 7.31 24 12 24z"
      />
      <path
        fill="#FBBC05"
        d="M5.28 14.31c-.24-.72-.38-1.49-.38-2.31s.14-1.59.38-2.31V6.6H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.4l3.99-3.09z"
      />
      <path
        fill="#EA4335"
        d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.6l3.99 3.09c.95-2.85 3.6-4.94 6.72-4.94z"
      />
    </svg>
  )
}

/**
 * Nút "Tiếp tục với Google" vẽ trực tiếp bằng giao diện MeetFlow (không dùng `<iframe>` của Google):
 * - Không bị viền/nền trắng xấu xí khi bật chế độ tối (`color-scheme: dark`).
 * - Rộng khít 100% khung biểu mẫu trên cả điện thoại lẫn máy tính.
 * - Bấm gọi trực tiếp `requestAccessToken` ngay trong sự kiện chạm nên không bị Safari / Chrome trên điện thoại chặn popup.
 */
export default function GoogleSignInButton({
  disabled = false,
  onSuccess,
  onError,
}: {
  disabled?: boolean
  onSuccess: (res: TokenResponse) => void
  onError: (msg: string) => void
}) {
  const { data: cfg } = useQuery({
    queryKey: ['auth-config'],
    queryFn: getAuthConfig,
    staleTime: Infinity,
    retry: false,
  })

  const tokenClientRef = useRef<GoogleTokenClient | null>(null)
  const onSuccessRef = useRef(onSuccess)
  const onErrorRef = useRef(onError)

  useEffect(() => {
    onSuccessRef.current = onSuccess
    onErrorRef.current = onError
  }, [onSuccess, onError])

  const [ready, setReady] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const clientId = cfg?.google_client_id?.trim() ?? ''
  const lanIp = isPrivateLanIp(window.location.hostname)
  const inApp = isInAppWebView()

  useEffect(() => {
    if (!clientId || lanIp) return
    let cancelled = false

    void loadGoogleScript()
      .then(() => {
        if (cancelled || !window.google?.accounts?.oauth2) return
        tokenClientRef.current = window.google.accounts.oauth2.initTokenClient({
          client_id: clientId,
          scope: 'openid email profile',
          callback: async (res) => {
            if (res.error || !res.access_token) {
              setSubmitting(false)
              if (res.error && res.error !== 'access_denied') {
                onErrorRef.current('Không đăng nhập được bằng Google. Hãy thử lại hoặc dùng Email bên dưới.')
              }
              return
            }
            try {
              const auth = await loginWithGoogle({ access_token: res.access_token })
              onSuccessRef.current(auth)
            } catch (err) {
              onErrorRef.current(errorMessage(err, 'Đăng nhập Google thất bại'))
            } finally {
              setSubmitting(false)
            }
          },
          error_callback: (err) => {
            setSubmitting(false)
            if (err.type === 'popup_failed_to_open') {
              onErrorRef.current('Trình duyệt đã chặn cửa sổ đăng nhập Google — hãy cho phép cửa sổ bật lên (Popup).')
            }
            // popup_closed: người dùng tự đóng bảng chọn tài khoản → không báo lỗi đỏ
          },
        })
        setReady(true)
      })
      .catch(() => {
        if (!cancelled) setReady(false)
      })

    return () => {
      cancelled = true
    }
  }, [clientId, lanIp])

  if (!clientId) return null

  if (lanIp) {
    return (
      <p className="rounded-xl bg-slate-100 px-3 py-2 text-xs text-slate-500">
        Đang mở qua địa chỉ IP mạng LAN nên Google không cho đăng nhập nhanh — hãy dùng Email & mật khẩu bên dưới.
      </p>
    )
  }

  function handleClick() {
    onError('')
    if (inApp) {
      onError(
        'Trình duyệt tích hợp trong Zalo / Messenger chặn đăng nhập Google — hãy bấm biểu tượng ⋯ chọn "Mở bằng trình duyệt" (Chrome / Safari), hoặc dùng Email bên dưới.',
      )
      return
    }
    if (!tokenClientRef.current) {
      onError('Đang tải kết nối Google, bạn bấm lại sau 1 giây nhé.')
      return
    }
    setSubmitting(true)
    tokenClientRef.current.requestAccessToken({ prompt: 'select_account' })
  }

  return (
    <div className="space-y-3">
      <button
        type="button"
        onClick={handleClick}
        disabled={disabled || submitting || !ready}
        className="flex w-full cursor-pointer items-center justify-center gap-2.5 rounded-xl border border-slate-200 bg-field px-4 py-2.5 text-sm font-semibold text-slate-800 shadow-xs transition hover:border-slate-300 hover:bg-slate-100 active:scale-[0.99] disabled:cursor-not-allowed disabled:opacity-60"
      >
        <GoogleLogo />
        <span>{submitting ? 'Đang kết nối Google…' : 'Tiếp tục với Google'}</span>
      </button>
      <div className="relative flex items-center py-0.5">
        <div className="grow border-t border-slate-200" />
        <span className="mx-3 shrink-0 text-xs text-slate-400">hoặc bằng email</span>
        <div className="grow border-t border-slate-200" />
      </div>
    </div>
  )
}
