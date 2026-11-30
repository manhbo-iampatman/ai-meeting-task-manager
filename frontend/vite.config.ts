import fs from 'node:fs'
import path from 'node:path'
import { defineConfig, type ProxyOptions } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Cách chạy:
//   npm run dev       → http://localhost:5173, chỉ máy này dùng (localhost vẫn được bật cam / mic)
//   npm run dev:lan   → https://<IP-máy>:5173, máy khác trong LAN vào được (cần chạy `scripts/setup_lan.py` trước)
//   npm run dev:web   → mở qua Internet bằng Ngrok / Cloudflare Tunnel (Ngrok tự bọc HTTPS ở ngoài,
//                       phòng họp kết nối thẳng tới LiveKit Cloud — xem `docs/HUONG_DAN_TEST_ONLINE.md`)
//   npx vite preview --mode web → chạy bản build đóng gói gọn qua cổng 5173 cho Ngrok (`start_web.bat`)
// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const lan = mode === 'lan'
  const web = mode === 'web'
  const certDir = path.resolve(import.meta.dirname, '../certs')
  const cert = path.join(certDir, 'lan-cert.pem')
  const key = path.join(certDir, 'lan-key.pem')
  if (lan && !(fs.existsSync(cert) && fs.existsSync(key))) {
    throw new Error('Chưa có chứng chỉ HTTPS. Chạy trước: backend\\.venv\\Scripts\\python scripts\\setup_lan.py')
  }
  const lanHttps = lan ? { cert: fs.readFileSync(cert), key: fs.readFileSync(key) } : undefined
  const extraHost = process.env.VITE_ALLOWED_HOST?.trim()
  const webHosts = ['.ngrok-free.app', '.ngrok-free.dev', '.ngrok.app', '.trycloudflare.com', ...(extraHost ? [extraHost] : [])]

  // Trình duyệt chỉ nói chuyện với MỘT địa chỉ (cổng 5173); Vite chuyển tiếp:
  //   /api → backend FastAPI (cổng 8000). ws: true → cả WebSocket (cập nhật realtime).
  //   /rtc → LiveKit (cổng 7880): kênh "tín hiệu" của phòng họp. Hình / tiếng thì đi
  //          thẳng tới LiveKit qua UDP 7882, không qua Vite.
  //   xfwd: true → gắn header X-Forwarded-For = IP thật của người dùng; thiếu nó thì backend
  //   thấy mọi người đều là 127.0.0.1 (giới hạn đăng nhập sai sẽ chặn nhầm cả LAN).
  const proxy: Record<string, string | ProxyOptions> = {
    '/api': { target: 'http://localhost:8000', ws: true, xfwd: true },
    '/rtc': { target: 'http://localhost:7880', ws: true },
  }

  return {
    plugins: [react(), tailwindcss()],
    server: {
      port: 5173,
      // host: true → nghe trên mọi card mạng, không chỉ localhost
      ...(lanHttps ? { host: true, https: lanHttps } : {}),
      ...(web ? { host: true, allowedHosts: webHosts } : {}),
      proxy,
    },
    preview: {
      port: 5173,
      strictPort: true,
      ...(lanHttps ? { host: true, https: lanHttps } : {}),
      ...(web ? { host: true, allowedHosts: webHosts } : {}),
      proxy,
    },
  }
})
