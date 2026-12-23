# MeetFlow

**Đề tài KLTN:** Nghiên cứu và xây dựng hệ thống quản lý công việc nhóm tích hợp AI tự động tóm tắt cuộc họp và tạo đầu việc.

- **Tiến độ hiện tại (đọc đầu tiên):** [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md)
- Kế hoạch chi tiết: [docs/KE_HOACH_PHUONG_AN_B.md](docs/KE_HOACH_PHUONG_AN_B.md)
- Khảo sát sản phẩm tương tự (Chương 1): [docs/KHAO_SAT_SAN_PHAM_TUONG_TU.md](docs/KHAO_SAT_SAN_PHAM_TUONG_TU.md)
- Giải thích kiến thức Giai đoạn 0: [docs/GIAI_THICH_GIAI_DOAN_0.md](docs/GIAI_THICH_GIAI_DOAN_0.md)
- Giải thích kiến thức Giai đoạn 2: [docs/GIAI_THICH_GIAI_DOAN_2.md](docs/GIAI_THICH_GIAI_DOAN_2.md)
- Giải thích kiến thức Giai đoạn 3: [docs/GIAI_THICH_GIAI_DOAN_3.md](docs/GIAI_THICH_GIAI_DOAN_3.md)
- Giải thích kiến thức Giai đoạn 4: [docs/GIAI_THICH_GIAI_DOAN_4.md](docs/GIAI_THICH_GIAI_DOAN_4.md)
- Giải thích kiến thức Giai đoạn 5: [docs/GIAI_THICH_GIAI_DOAN_5.md](docs/GIAI_THICH_GIAI_DOAN_5.md)
- Giải thích kiến thức Giai đoạn 6: [docs/GIAI_THICH_GIAI_DOAN_6.md](docs/GIAI_THICH_GIAI_DOAN_6.md)

## Cấu trúc

```
backend/      FastAPI + SQLAlchemy + RQ worker + AI (faster-whisper, Gemini)
frontend/     React + Vite + TypeScript + TailwindCSS
experiments/  Dữ liệu và script đánh giá (WER, F1) cho chương thực nghiệm
docs/         Kế hoạch, tài liệu giải thích, sơ đồ
scripts/      setup_lan.py — chuẩn bị chạy trong mạng LAN (IP, khóa LiveKit, chứng chỉ HTTPS)
docker-compose.yml   PostgreSQL + Redis + LiveKit (máy chủ phòng họp)
livekit.yaml         Cấu hình LiveKit
```

## Yêu cầu

- Python 3.12, Node.js 20+, Git
- Docker Desktop (chạy PostgreSQL + Redis + LiveKit)
- (Khuyến nghị) GPU NVIDIA — không cần cài CUDA Toolkit, thư viện CUDA cài qua pip

## Cài đặt lần đầu

```bash
# 1. CSDL + hàng đợi (LiveKit chỉ cần khi họp trong LAN / thử trên máy mình — xem mục Online Meeting)
docker compose up -d

# 2. Backend
cd backend
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-ai.txt     # thư viện AI, ~2GB
copy .env.example .env                 # rồi điền GEMINI_API_KEY, JWT_SECRET
# JWT_SECRET phải là chuỗi ngẫu nhiên ≥ 32 ký tự, nếu không backend sẽ từ chối chạy. Tạo bằng:
#   python -c "import secrets; print(secrets.token_urlsafe(48))"
alembic upgrade head                   # tạo bảng trong CSDL
python scripts\seed_demo.py            # (tuỳ chọn) dữ liệu demo — đăng nhập nam@example.com / demo1234

# 3. Frontend
cd ../frontend
npm install
```

## Chạy hằng ngày (3 cửa sổ terminal)

Không có Worker AI thì vẫn dùng được bảng công việc, nhưng cuộc họp tải lên sẽ đứng ở trạng thái "Đang chờ xử lý" và nút "Tóm tắt & tạo đầu việc" sẽ không ra kết quả.

| Terminal       | Thư mục    | Lệnh                                                         |
| -------------- | ---------- | ------------------------------------------------------------ |
| 1. Backend API | `backend`  | `.venv\Scripts\activate` rồi `uvicorn app.main:app --reload` |
| 2. Worker AI   | `backend`  | `.venv\Scripts\activate` rồi `python -m app.workers.worker`  |
| 3. Frontend    | `frontend` | `npm run dev`                                                |

Mở http://localhost:5173 để dùng ứng dụng. Trang http://localhost:5173/status cho biết thành phần nào đang chạy.
(Nhớ mở Docker Desktop trước. PostgreSQL của dự án chạy ở cổng **5433**.)
Tài liệu API (Swagger): http://localhost:8000/docs

**Máy ít RAM:** mặc định Docker được dùng tới 50% RAM. Giới hạn lại bằng cách tạo file `%USERPROFILE%\.wslconfig` với nội dung dưới đây, chạy `wsl --shutdown` rồi mở lại Docker Desktop (giới hạn này áp dụng cho mọi dự án dùng Docker trên máy; muốn bỏ thì xóa file):

```ini
[wsl2]
memory=3GB
processors=4
```

## Nhận dạng giọng nói (chọn bộ trong `backend/.env`)

| Biến | Ý nghĩa |
| --- | --- |
| `STT_PROVIDER` | `elevenlabs` (đang dùng, cần `ELEVENLABS_API_KEY`), `gemini` (dùng `GEMINI_API_KEY`) hoặc `local` (Whisper trên máy, không gửi âm thanh ra ngoài) |
| `STT_FALLBACK_LOCAL` | `true` = dịch vụ đám mây lỗi thì tự chạy Whisper trên máy |
| `STT_KEYTERMS` | `true` = gửi tên + biệt danh thành viên làm từ khóa gợi ý (ElevenLabs, +20% phí) |
| `ELEVENLABS_STT_MODEL` / `GEMINI_STT_MODEL` | Mô hình cụ thể, mặc định `scribe_v3` / `gemini-3.5-transcribe` |

Chi tiết và số liệu so sánh: `docs/GIAI_THICH_GIAI_DOAN_3.md` mục 9. Đổi `.env` xong phải **khởi động lại Worker AI**.

## Tóm tắt bằng AI (Giai đoạn 4)

Mở một cuộc họp đã có bản ghi rồi bấm **"✨ Tóm tắt & tạo đầu việc"**. Cấu hình trong `backend/.env`:

| Biến           | Ý nghĩa                                                                              |
| -------------- | ------------------------------------------------------------------------------------ |
| `LLM_PROVIDER` | `gemini` (mặc định, cần Internet + `GEMINI_API_KEY`) hoặc `ollama` (chạy trên máy)   |
| `GEMINI_MODEL` | Mô hình Gemini chính, mặc định `gemini-3.5-flash` |
| `GEMINI_FALLBACK_MODEL` | Mô hình dự phòng, mặc định `gemini-3.5-flash-lite`. Mô hình chính quá tải / hết hạn mức (429, 503, 504, hết giờ) thì tự chuyển sang. Để trống = tắt |
| `LLM_TIMEOUT_SEC` | Chờ mỗi lần gọi Gemini tối đa bao nhiêu giây (mặc định 60) |
| `OLLAMA_MODEL` | Mô hình Ollama, mặc định `qwen2.5:3b` (cài Ollama rồi chạy `ollama pull qwen2.5:3b`) |

Đổi `.env` xong phải **khởi động lại Worker AI**.

## Duyệt & đẩy lên bảng (Giai đoạn 5)

- Trưởng nhóm hoặc người tải cuộc họp lên: mục **"Duyệt đầu việc"** trên trang cuộc họp → sửa, bỏ tick → **"⬆ Đẩy N việc lên bảng"**.
- Người chưa có tài khoản được giao **theo tên** ("Duy", "Su"). Tên đó hiện ở mục **"Tên chưa có người nhận"** trên trang nhóm; người đó vào nhóm bằng link mời rồi bấm **"Đây là tôi"**. Trưởng nhóm được báo và có thể hoàn tác.
- Lấy code mới xong: `alembic upgrade head` rồi khởi động lại API + Worker AI.

## Email thông báo (F23–F25)

- **F23** khi đẩy việc từ cuộc họp lên bảng · **F24** khi việc bạn giao được chuyển sang cột hoàn thành · **F25** tổng kết cuối ngày cho trưởng nhóm (mặc định 18:00, `DAILY_DIGEST_HOUR`).
- Gửi qua Gmail SMTP: bật Xác minh 2 bước cho Gmail → tạo **Mật khẩu ứng dụng** (https://myaccount.google.com/apppasswords) → điền `SMTP_USER` (địa chỉ Gmail) và `SMTP_PASSWORD` (16 ký tự) trong `backend/.env` rồi khởi động lại backend. Để trống = không gửi, chỉ ghi log.
- Link trong email lấy từ `APP_URL` (để trống = tự lấy địa chỉ công khai trong `CORS_ORIGINS`).
- Mỗi người tự tắt email ở **hồ sơ cá nhân** (bấm vào tên mình) → bỏ chọn "Nhận email thông báo".
- F22: sau khi đẩy lên bảng, mục **"Đã lên bảng"** có tin nhắn soạn sẵn để dán vào Zalo / Messenger.

## Phòng họp trực tuyến "Online Meeting" (Giai đoạn 6)

Trang nhóm → **"📹 Online Meeting"** → màn hình chờ → **"Vào phòng"** (lúc này phòng mới được tạo; nhóm đang có phòng thì nút thành **"Tham gia phòng"**). Trong phòng: cam, mic, chia sẻ màn hình. Chủ phòng bấm **"● Bắt đầu ghi"** → mỗi người được ghi âm riêng → kết thúc phòng là có cuộc họp với **bản ghi có tên người nói**.

**Chỉ thử trên máy mình:** `docker compose --profile lan up -d` (bật thêm LiveKit), `alembic upgrade head`, khởi động lại Backend API + Worker AI, rồi dùng `http://localhost:5173` như thường.

**Cho máy khác trong cùng Wi-Fi vào họp** (trình duyệt chỉ cho bật cam / mic trên `https`):

```bash
backend\.venv\Scripts\python scripts\setup_lan.py   # dò IP máy, tạo khóa LiveKit + chứng chỉ HTTPS tự ký (certs/)
docker compose --profile lan up -d                   # nạp lại LiveKit với IP mới
# khởi động lại Backend API, rồi:
cd frontend
npm run dev:lan                                      # https://<IP-máy>:5173
```

- Mọi người mở `https://<IP-máy>:5173`, lần đầu bấm **Nâng cao → Vẫn tiếp tục** (chứng chỉ tự ký).
- Gửi **link phòng** (nút "Chép link mời" trong phòng): người chưa ở trong nhóm đăng nhập / đăng ký xong là tự vào nhóm rồi vào phòng.
- Máy đổi mạng (đổi Wi-Fi, phát hotspot) → IP đổi → chạy lại `setup_lan.py` và `docker compose --profile lan up -d`.
- Windows hỏi quyền tường lửa cho Node.js thì chọn cho phép. Vào được web mà không thấy hình / tiếng → mở cổng **7881 (TCP)** và **7882 (UDP)**.

| Biến (`backend/.env`) | Ý nghĩa |
| --- | --- |
| `LIVEKIT_URL` | Nơi backend gọi API quản lý phòng, mặc định `http://localhost:7880` |
| `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | Cặp khóa ký vé vào phòng — phải trùng với `.env` ở thư mục gốc (Docker đọc). `setup_lan.py` tự điền cả hai nơi |
| `ROOM_MAX_PARTICIPANTS` | Số người tối đa mỗi phòng, mặc định 6 |
| `ROOM_EMPTY_CLOSE_SEC` | Mọi người rời hết quá bấy nhiêu giây thì phòng tự đóng, mặc định 30 |
| `ROOM_UNJOINED_CLOSE_SEC` | Phòng vừa tạo mà không ai vào được (lỗi kết nối…): đóng sau bấy nhiêu giây, mặc định 60 |
| `ROOM_HOST_ABSENT_SEC` | Chủ phòng vắng quá bấy nhiêu giây (phòng còn người) thì nhượng quyền cho người vào sớm nhất, mặc định 60 |
| `ROOM_UPLOAD_WAIT_SEC` | Phòng kết thúc: chờ ghi âm của mọi người tối đa bấy nhiêu giây, mặc định 120 |

## Kiểm tra nhanh

```bash
cd backend
.venv\Scripts\python -m pytest                         # test backend
.venv\Scripts\python scripts\test_whisper.py file.mp3  # chạy thử Whisper trên GPU
```

## Dữ liệu thử nghiệm

```bash
backend\.venv\Scripts\pip install -r experiments\requirements.txt
backend\.venv\Scripts\python experiments\make_sample_meeting.py   # sinh cuộc họp tiếng Việt giả lập + đáp án chuẩn
backend\.venv\Scripts\python experiments\eval_extraction.py       # chấm bước trích xuất đầu việc (Precision / Recall / F1)
```
