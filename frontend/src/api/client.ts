import axios from 'axios'
import { useAuth } from '../stores/auth'

// Một "client" dùng chung để gọi backend.
// Header `ngrok-skip-browser-warning` giúp các request API đi qua Ngrok miễn phí không bị trang cảnh báo chặn giữa chừng.
export const api = axios.create({
  baseURL: '/api',
  headers: { 'ngrok-skip-browser-warning': '1' },
})

// Interceptor: tự gắn JWT vào MỌI request → không phải viết lại ở từng chỗ gọi API.
api.interceptors.request.use((config) => {
  const token = useAuth.getState().token
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

const PUBLIC_AUTH_PATHS = new Set(['/auth/login', '/auth/register', '/auth/google', '/auth/config'])

function isPublicAuthUrl(url: string): boolean {
  const raw = url.split('?')[0].replace(/\/+$/, '')
  const path = raw.startsWith('/api/') ? raw.slice(4) : raw.startsWith('/') ? raw : `/${raw}`
  return PUBLIC_AUTH_PATHS.has(path)
}

let onUnauthorized: (() => void) | null = null

/** Đăng ký hàm dọn bộ nhớ đệm (React Query) khi phiên hết hạn (401). */
export function registerUnauthorizedHandler(fn: (() => void) | null) {
  onUnauthorized = fn
}

// Token hết hạn / không hợp lệ (401) → đăng xuất, xóa cache và quay về trang đăng nhập.
api.interceptors.response.use(
  (res) => res,
  (error) => {
    const url: string = error.config?.url ?? ''
    if (error.response?.status === 401 && !isPublicAuthUrl(url)) {
      useAuth.getState().logout()
      onUnauthorized?.()
    }
    return Promise.reject(error)
  },
)

export type ComponentStatus = {
  status: 'ok' | 'error' | 'not_installed'
  detail?: string
}

export type HealthResponse = {
  app: string
  backend: ComponentStatus
  database: ComponentStatus
  redis: ComponentStatus
  worker: ComponentStatus
  livekit: ComponentStatus
  gpu: ComponentStatus
  ai_config: { stt: string; whisper_model: string; llm: string }
}

export const getHealth = () => api.get<HealthResponse>('/health').then((r) => r.data)
