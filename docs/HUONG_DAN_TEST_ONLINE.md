# Hướng dẫn mở MeetFlow qua Internet để test cuộc họp thật & Đăng nhập Google

Tài liệu này hướng dẫn cách mở MeetFlow cho nhóm bạn ngồi ở nhà (dùng Wi-Fi riêng hoặc 4G) vào họp trực tuyến, đăng nhập 1 chạm bằng Gmail, trong khi **toàn bộ Database, AI Whisper (GPU RTX 3050) và file ghi âm vẫn nằm ngay trên laptop của bạn** để phục vụ thực nghiệm Giai đoạn 7.

---

## Tổng quan kiến trúc khi mở ra Internet

```
Điện thoại / Laptop bạn bè (ở bất kỳ đâu)
   │
   ├── 1. Mở web + gọi API + tải khúc ghi âm ──► https://<tên-miền>.ngrok-free.app ──► Laptop của bạn (Vite 5173 → FastAPI 8000 → Whisper GPU)
   │
   └── 2. Hình ảnh & âm thanh lúc đang họp  ──► wss://<dự-án>.livekit.cloud       ──► LiveKit Cloud (miễn phí 50 GB/tháng, xuyên mọi tường lửa/4G)
```

---

## Bước 1. Lấy tài khoản Ngrok & tên miền cố định miễn phí (làm 1 lần — 3 phút)

1. Đăng ký tài khoản miễn phí tại https://dashboard.ngrok.com/signup (bấm đăng nhập bằng Google).
2. Cài Ngrok lên Windows (chạy trong PowerShell):
   ```powershell
   winget install Ngrok.Ngrok
   ```
   *(Sau khi cài xong, tắt cửa sổ PowerShell đi mở lại để nhận lệnh `ngrok`).*
3. Trong trang quản trị Ngrok → mục **Getting Started → Your Authtoken**, chép lệnh `ngrok config add-authtoken <mã>` dán vào PowerShell chạy 1 lần.
4. Vào mục **Domains** (https://dashboard.ngrok.com/domains):
   - Ngrok **đã tạo sẵn tự động 1 tên miền miễn phí** nằm ngay ở dòng đầu tiên trong bảng (có đuôi `.ngrok-free.dev` hoặc `.ngrok-free.app`).
   - ⚠️ **Đừng bấm nút `+ New Domain`** (tạo tên miền thứ 2 hoặc tự đặt tên mới bị đòi nâng cấp trả phí) — chỉ cần bấm ra ngoài tắt hộp thoại đi và **copy luôn tên miền có sẵn ở dòng đầu tiên trong bảng** là dùng vĩnh viễn miễn phí!

---

## Bước 2. Tạo dự án LiveKit Cloud miễn phí (làm 1 lần — 3 phút)

Vì đường truyền video/âm thanh trực tiếp (UDP) bị cục Wi-Fi gia đình chặn khi đi từ ngoài Internet vào, ta dùng máy chủ chuyển tiếp miễn phí của LiveKit Cloud:

1. Vào https://cloud.livekit.io → đăng nhập bằng Google → đặt tên dự án (ví dụ `meetflow`), chọn gói **Build (Free — 0$)**.
2. Vào mục **Settings → Keys** → bấm **Add new key** → hệ thống hiện ra 3 thông số:
   - **WebSocket URL:** dạng `wss://meetflow-xxxx.livekit.cloud`
   - **API Key:** dạng `APIxxxxxxxx`
   - **API Secret:** chuỗi bí mật dài

---

## Bước 3. Tạo mã "Đăng nhập bằng Google" (tùy chọn — 4 phút)

*(Nếu chưa làm bước này ngay, trang đăng nhập vẫn chạy bình thường bằng Email + Mật khẩu).*

1. Mở https://console.cloud.google.com/apis/credentials (đăng nhập Gmail của bạn, tạo 1 Project mới nếu chưa có).
2. Vào mục **OAuth consent screen** (hoặc **Google Auth Platform → Branding / Audience**):
   - Chọn **External** → điền App name: `MeetFlow`, email của bạn → **Save**.
   - Ở mục **Audience (Publishing status)**: nếu đang là *Testing*, bấm **Publish App** (chuyển sang *In production*) để **bất kỳ Gmail nào của bạn bè cũng đăng nhập được** mà không cần thêm tay từng email vào danh sách test. *(Vì app chỉ xin thông tin cơ bản `email` và `profile` nên Google cho Publish ngay lập tức, không cần xét duyệt).*
3. Quay lại **Credentials** → bấm **+ Create Credentials → OAuth client ID**:
   - **Application type:** chọn **Web application**.
   - **Authorized JavaScript origins** — bấm **+ Add URI** và thêm **ĐÚNG 2 dòng sau** (không có dấu `/` ở cuối):
     - `http://localhost:5173`
     - `https://<tên-miền-ngrok-ở-bước-1>` *(ví dụ: `https://meetflow-manh.ngrok-free.app`)*
   - Bấm **Create** → chép mã **Client ID** (có đuôi `.apps.googleusercontent.com`).

---

## Bước 4. Ghi cấu hình vào MeetFlow (1 lệnh duy nhất)

Tại thư mục gốc `D:\KLTN\DT2`, chạy:

```powershell
backend\.venv\Scripts\python scripts\setup_web.py
```

Nhập lần lượt tên miền Ngrok, 3 thông số LiveKit Cloud và Google Client ID vừa lấy ở trên → script tự cập nhật `backend/.env` (giữ nguyên khóa Gemini và khóa bảo mật sẵn có).

---

## Bước 5. Bật hệ thống để gửi link cho nhóm vào họp

### Cách 1 — Chạy nhanh tự động (khuyên dùng)

Tại thư mục gốc `D:\KLTN\DT2`, bấm đúp (hoặc gõ trong PowerShell):

```powershell
.\start_web.bat
```

Script tự mở Docker Desktop (nếu đang tắt, chờ khoảng 1–2 phút), bật PostgreSQL + Redis rồi mở 4 cửa sổ độc lập: **Backend API**, **Worker AI**, **Frontend Web** (tự build đóng gói gọn rồi chạy `vite preview --mode web` ở cổng `5173` để giảm >95% số request tải file lẻ qua Ngrok Free), và **Ngrok Tunnel** (tự nối lại nếu rớt mạng).

Khi họp xong, chạy lệnh sau để tắt gọn cả 4 cửa sổ và dừng luôn PostgreSQL / Redis cho nhẹ máy (dữ liệu vẫn còn nguyên):

```powershell
.\stop_web.bat
```

Dừng xong, script hỏi có tắt luôn Docker Desktop không: bấm **C** để trả lại khoảng 2,5 GB RAM cho máy, bấm **K** nếu sắp bật lại ngay (15 giây không bấm thì tự tắt).

### Cách 2 — Mở thủ công từng cửa sổ PowerShell

Bật CSDL & hàng đợi:
```powershell
docker compose up -d postgres redis
```

Mở 4 cửa sổ PowerShell:
1. **Backend API:**
   ```powershell
   cd backend; .\.venv\Scripts\uvicorn app.main:app --port 8000
   ```
2. **Worker AI (nhận dạng giọng nói bằng GPU + tóm tắt Gemini):**
   ```powershell
   cd backend; .\.venv\Scripts\python -m app.workers.worker
   ```
3. **Frontend (đóng gói gọn & chạy preview qua cổng 5173):**
   ```powershell
   cd frontend; npm run build; npx vite preview --mode web
   ```
4. **Ngrok (nối ra Internet):**
   ```powershell
   ngrok http --url=<tên-miền-ngrok-của-bạn> 5173
   ```

👉 Gửi link `https://<tên-miền-ngrok-của-bạn>` (hoặc link phòng họp `/room/<mã>` sau khi mở phòng) cho bạn bè:
- Lần đầu mở link Ngrok miễn phí trên trình duyệt, bấm nút màu xanh **"Visit Site"** 1 lần là vào thẳng MeetFlow.
- Bấm **"Tiếp tục với Google"** để đăng nhập ngay bằng Gmail (ai có tên Gmail là biệt danh thì bấm vào ảnh đại diện góc trên phải → đổi sang **Họ và tên thật** để biên bản họp ghi tên chuẩn).

---

## Khi đi bảo vệ khóa luận (quay về mạng LAN nội bộ không cần Internet ngoài)

Chỉ cần chạy lại đúng 1 lệnh quen thuộc:
```powershell
backend\.venv\Scripts\python scripts\setup_lan.py
docker compose --profile lan up -d
```
rồi chạy `npm run dev:lan` như trong `docs/GIAI_THICH_GIAI_DOAN_6.md` — hệ thống tự chuyển `LIVEKIT_URL` về lại Docker trên máy bạn!
