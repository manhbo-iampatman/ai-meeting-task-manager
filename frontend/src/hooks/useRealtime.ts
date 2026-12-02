import { useEffect, useRef, useState } from 'react'
import { useAuth } from '../stores/auth'

/**
 * Kết nối WebSocket tới 1 "phòng" (vd. "boards/1", "workspaces/3").
 * Token KHÔNG đặt trên đường link (link bị ghi vào log server): mở kết nối xong thì gửi token
 * trong tin nhắn đầu tiên; server trả `auth_ok` mới tính là đã kết nối.
 * Mất kết nối thì tự kết nối lại sau 2, 4, 8… tối đa 15 giây (exponential backoff).
 * Trả về `true/false` = đang kết nối hay không.
 */
export function useRealtime(
  path: string | null,
  onMessage: (msg: Record<string, unknown>) => void,
  onReconnect?: () => void,
) {
  const token = useAuth((s) => s.token)
  const [connected, setConnected] = useState(false)
  const handler = useRef(onMessage)
  const reconnectHandler = useRef(onReconnect)
  useEffect(() => {
    handler.current = onMessage // luôn dùng hàm mới nhất mà không phải kết nối lại
    reconnectHandler.current = onReconnect
  })

  useEffect(() => {
    if (!token || !path) return
    let ws: WebSocket | null = null
    let retry: number | undefined
    let ping: number | undefined
    let closedByUs = false
    let attempt = 0
    let hasConnected = false

    const connect = () => {
      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${window.location.host}/api/ws/${path}`)
      ws.onopen = () => {
        ws?.send(JSON.stringify({ type: 'auth', token }))
        ping = window.setInterval(() => ws?.readyState === WebSocket.OPEN && ws.send('ping'), 25000)
      }
      ws.onmessage = (ev) => {
        let msg: Record<string, unknown>
        try {
          msg = JSON.parse(ev.data)
        } catch {
          return /* bỏ qua tin nhắn lỗi */
        }
        if (msg.type === 'auth_ok') {
          const isReconnect = hasConnected || attempt > 0
          hasConnected = true
          attempt = 0
          setConnected(true)
          if (isReconnect) reconnectHandler.current?.()
          return
        }
        handler.current(msg)
      }
      ws.onclose = (ev) => {
        setConnected(false)
        window.clearInterval(ping)
        // Mã 1008 (policy/auth): mất quyền hoặc tài nguyên không còn → dừng thử nối lại
        if (!closedByUs && ev.code !== 1008) {
          attempt += 1
          retry = window.setTimeout(connect, Math.min(1000 * 2 ** attempt, 15000))
        }
      }
    }
    connect()

    return () => {
      closedByUs = true
      window.clearTimeout(retry)
      window.clearInterval(ping)
      ws?.close()
    }
  }, [path, token])

  return connected
}
