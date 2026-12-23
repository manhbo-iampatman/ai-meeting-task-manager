# HANDOFF — Bàn giao ngữ cảnh dự án MeetFlow

Lập ngày **23/12/2026**, sau khi đọc lại toàn bộ tài liệu, code, lịch sử git và chạy lại test.

> **Dành cho model / trợ lý mới:** đọc file này trước, rồi `CLAUDE.md` (quy trình bắt buộc), rồi `docs/PROJECT_STATUS.md` (sổ tiến độ). Ba file này đủ để làm tiếp mà không cần lịch sử chat.
> File này an toàn để đưa lên GitHub: không có mật khẩu, khóa API hay thông tin cá nhân. Giữ như vậy khi cập nhật.

---

## 1. Tóm tắt trong 1 phút

- **MeetFlow** là sản phẩm khóa luận: quản lý công việc nhóm (Kanban) + AI chuyển ghi âm cuộc họp thành biên bản và đầu việc, duyệt xong thì đẩy lên bảng. Có cả phòng họp trực tuyến riêng.
- **Phần lập trình coi như xong** (F01–F29, trừ F19 đã bỏ). Mã F01–F29 giải thích ở `KE_HOACH_PHUONG_AN_B.md` mục 4, 13, 17.
- **Phần khóa luận còn nhiều:** chưa có cuộc họp thật nào để thực nghiệm, chưa có sơ đồ cho Chương 3, chưa viết báo cáo.
- Đợt code F22–F25 (tin nhắn Zalo + email) và chế độ nhẹ **đã commit và push lên `dev` ngày 23/12**; `main` chưa có 2 commit này.
- Đề cương kết thúc **28/02/2027**; Tết rơi vào khoảng 06/02/2027.

## 2. Cách làm việc với người dùng (bắt buộc)

- Trả lời bằng **tiếng Việt dễ hiểu**. Người dùng là sinh viên, không phải lập trình viên chuyên nghiệp, và phải tự bảo vệ đề tài trước hội đồng, nên cần giải thích cả lý do.
- **Không tự giả định.** Nguyên văn yêu cầu:
  - "trong quá trình tìm lỗi và sửa lỗi, nếu có chỗ nào k rõ hãy hỏi ý kiến của t, đừng tự giả định rồi viết vào luôn nhé"
  - "Còn thông tin trong lúc làm hãy hỏi tôi đừng tự giả định rồi điền vào nhé"
  - Cách làm hợp ý: đọc tài liệu và code trước, gom các điểm thật sự chưa rõ thành **một lượt hỏi**, mỗi câu có phương án đề xuất.
- Hết mỗi giai đoạn thì báo cáo theo mẫu 7 mục trong `CLAUDE.md` phần IV.
- **Phải hỏi trước khi:** đổi CSDL có rủi ro, xóa dữ liệu, dùng dịch vụ tốn phí, đưa lên production, đổi cấu hình hệ thống Windows.
- Nói rõ mức xác minh: đã viết / đã chạy thử / đã test / người dùng đã thử tay.

**Git**
- Làm việc trên nhánh `dev`, **chỉ commit khi người dùng bảo**. `main` chỉ nhận các mốc, gộp bằng Pull Request.
- `gh` trên máy chưa đăng nhập, nên người dùng tự bấm gộp PR trên trang GitHub.
- Repo **công khai**. Không bao giờ commit `backend/.env`, `docs/*.docx`, `docs/chu_ky_*.png`, `experiments/data/`.

**Bảo mật**
- Không dán khóa API vào chat. Không nhắc lại mật khẩu, số điện thoại, địa chỉ, email của người dùng.
- Tài khoản test nằm ở `experiments/data/fake_mic/tai_khoan_test.txt` (không có trên git).
- Không nhập thông tin thẻ, không tạo tài khoản thay người dùng.

## 3. Hiện trạng git

| Nhánh | Commit | Ghi chú |
|---|---|---|
| `dev` | 2 commit ngày 23/12, nằm trên `173768f` (02/12) | Đã push, khớp với `origin/dev`. Xem `git log -3` |
| `main` | `52132db` (02/12) | Đã gộp `dev` bằng PR số 1; **chưa có** 2 commit ngày 23/12 |

**Đã commit và push ngày 23/12** (người dùng đồng ý), tách 2 commit trên `dev`:
1. **F22–F25** (`21e2122`): code làm từ 02/12, gồm 5 file mới trong bảng dưới.
2. **Chế độ nhẹ + tài liệu** (commit ngay sau `21e2122`; mục 6): `docker-compose.yml`, `start_web.bat`, `stop_web.bat`, `scripts/setup_lan.py`, câu báo trong `routes/health.py` và `room_service.py`, `tests/test_rooms.py`, phần còn lại của `README.md`, 2 file hướng dẫn trong `docs/`, `PROJECT_STATUS.md` và file handoff này.

Không còn thay đổi nào chưa commit. Khi tới mốc thì gộp `dev` vào `main` bằng Pull Request (người dùng tự bấm gộp).

| File mới | Việc |
|---|---|
| `backend/app/services/email_service.py` | Gửi email qua Gmail SMTP; chưa cấu hình thì chỉ ghi log |
| `backend/app/services/digest_service.py` | F25: tổng kết 18:00 cho trưởng nhóm |
| `backend/alembic/versions/a7d4e8b2c915_…py` | Thêm `users.email_notifications`, `tasks.completed_at`. **Đã chạy trên CSDL dev** |
| `backend/tests/test_email_notifications.py` | 12 test |
| `frontend/src/lib/shareMessage.ts` | F22: soạn tin nhắn dán Zalo |

Vì migration đã chạy trên CSDL dev, đừng lùi commit F22–F25 mà không hạ migration.

## 4. Kết quả kiểm tra ngày 23/12

| Kiểm tra | Kết quả |
|---|---|
| Test backend | ✅ 450/450 đạt |
| Kiểu dữ liệu giao diện (`tsc`) | ✅ đạt |
| Lint giao diện (`oxlint`) | ✅ không lỗi, còn vài cảnh báo |
| Dựng CSDL từ số 0 bằng 12 migration | ✅ chạy hết, khớp với code (`alembic check`) |
| TODO / code bỏ dở | Không có |
| File bí mật trên git | Không có |

Test lần này chạy bằng PostgreSQL tạm và Redis giả vì Docker đang tắt. **Chưa kiểm tra lại** trong lần này: giao diện trên trình duyệt, phòng họp, ElevenLabs, Gemini, gửi email thật.

## 5. Việc còn lại

Ký hiệu người làm: 🤖 trợ lý làm được · 👤 người dùng phải làm · ❓ cần người dùng quyết trước.

### A. Lập trình — còn ít

| # | Việc | Ai | Ghi chú |
|---|---|---|---|
| A1 | ~~Commit + push F22–F25 và chế độ nhẹ~~ | ✅ | Xong 23/12, 2 commit trên `dev` (mục 3). Chưa gộp vào `main` |
| A2 | ~~Chế độ nhẹ cho laptop~~ | ✅ | Xong 23/12, xem mục 6. Còn lag thì cân nhắc bỏ hẳn Docker (cần hỏi) |
| A3 | Sửa lỗi: email tổng kết có thể mất cả ngày | 🤖 | Đã tái hiện 23/12. `digest_service.run_if_due` đặt khóa Redis **trước** khi gửi. CSDL lỗi đúng lúc đó thì khóa vẫn còn, phút sau không gửi lại, trái với ghi chú trong `main.py`. Hướng sửa: gặp lỗi thì xóa khóa |
| A4 | Sửa lỗi: tiêu đề có dấu xuống dòng làm hỏng lượt gửi email | 🤖 | Đã tái hiện 23/12. `send_email` gán `Subject` ngoài khối `try`, nên lỗi bay ra và các email sau trong cùng lượt không được gửi. Chỉ xảy ra khi đã cấu hình SMTP; hiếm gặp. Hướng sửa: gộp khoảng trắng trong tiêu đề, đưa phần tạo email vào `try` |
| A5 | Câu báo sai khi LiveKit Cloud lỗi | 🤖 | Ở chế độ Internet mà không tạo được phòng, app vẫn bảo "mở Docker Desktop…" dù đang dùng LiveKit Cloud (`room_service.py`, `health.py`). Nhỏ, có từ trước |

### B. Thử tay — cần thiết bị / người thật

| # | Việc | Ai |
|---|---|---|
| B1 | Xóa một người khỏi nhóm **đúng lúc đang ghi âm** → máy người đó hiện thẻ "phần ghi âm còn lại không gửi được", không còn hộp "Rời trang?" | 👤 |
| B2 | Người bị xóa bấm **Chấp nhận** lời mời mới → vào lại nhóm và phòng được | 👤 |
| B3 | Họp bằng **mic thật**; một người nghe **loa ngoài** (tiếng vọng); **tắt mạng giữa buổi** rồi bật lại | 👤 |
| B4 | Gửi **email thật**: tự điền `SMTP_USER`, `SMTP_PASSWORD` (mật khẩu ứng dụng Gmail) vào `backend/.env`, xem hướng dẫn trong README | 👤 |

B1, B2 là mục ⏳ trong `RA_SOAT_LOGIC_01_12.md`. B3 có thể làm chung với buổi họp thu dữ liệu ở phần C.

### C. Thực nghiệm (Chương 4) — tốn thời gian nhất, chưa có số liệu nào

| # | Việc | Ai | Ghi chú |
|---|---|---|---|
| C1 | Chốt **TN1 so sánh những bộ nhận dạng nào** | ❓ | Đề cương chỉ ghi so sánh các cỡ Whisper, nhưng sản phẩm nay dùng ElevenLabs. Cần hỏi giảng viên hướng dẫn. `exp1_stt.py` đã hỗ trợ sẵn cả hai hướng |
| C2 | Thu **10–20 cuộc họp thật**, mỗi cuộc 3–15 phút | 👤 | Hiện có 0. Cần rủ người nên bắt đầu sớm |
| C3 | Gõ bản ghi chuẩn và danh sách đầu việc chuẩn, **không mở kết quả của hệ thống trước** | 👤 | `experiments/README.md` mục 2.1 |
| C4 | Cài Ollama + `qwen2.5:3b` | 👤 🤖 | Máy chưa cài |
| C5 | Chạy TN1–TN4, vẽ biểu đồ | 🤖 ❓ | Script đã xong. ElevenLabs / Gemini tính phí → hỏi trước |

Số liệu sơ bộ đã có (01/12, **một người tự đọc** 4 kịch bản, 498 từ): Whisper `large-v3` sai 24,9%, ElevenLabs `scribe_v3` 8,4%, Gemini 8,6%. Mẫu nhỏ, chỉ để tham khảo.

### D. Tài liệu thiết kế (Chương 3) — chưa có

| # | Việc | Ai |
|---|---|---|
| D1 | Sơ đồ use case | 🤖 |
| D2 | ERD, vẽ từ `backend/app/models` (bản nháp ở KE_HOACH mục 5 đã cũ) | 🤖 |
| D3 | Sơ đồ tuần tự "ghi âm → công việc" và sơ đồ hoạt động của pipeline AI | 🤖 |
| D4 | Wireframe các màn hình chính | 🤖 |

Không phụ thuộc phần C nên làm được ngay, và không cần bật Docker.

### E. Hoàn thiện

| # | Việc | Ai | Ghi chú |
|---|---|---|---|
| E1 | `TEST_REPORT` (báo cáo kiểm thử) | 🤖 | Lấy từ 450 test + các lần thử tay |
| E2 | Dọn dữ liệu thử, tạo dữ liệu demo | 🤖 ❓ | Đã có `backend/scripts/seed_demo.py`. Hỏi trước khi xóa |
| E3 | Quay video demo dự phòng | 👤 | |
| E4 | Thử sao lưu / khôi phục CSDL | 🤖 | `CLAUDE.md` bước 8 yêu cầu; chưa có script |
| E5 | Bảo mật còn tồn tại: token sống 7 ngày không thu hồi được; thư viện chưa ghim phiên bản; backend chưa có lint; chưa có CI | 🤖 ❓ | Có thể làm, hoặc ghi vào "Hạn chế" |
| E6 | Rà soát pháp lý dữ liệu cá nhân (âm thanh gửi sang ElevenLabs, bản ghi gửi sang Gemini) | 🤖 👤 | Nên có mẫu xin phép người tham gia họp **trước khi làm C2** |
| E7 | Sửa tài liệu cho khớp | 🤖 | Xem dưới |

Chỗ tài liệu đang lệch (E7):
- `KE_HOACH` mục 3, 7, 11 và `experiments/README.md` vẫn ghi so sánh **PhoWhisper**, đã bỏ từ 20/11.
- `KE_HOACH` mục 3 vẫn ghi nhận dạng chính là `large-v3-turbo`; thực tế là ElevenLabs, dự phòng Whisper `large-v3`.
- `KE_HOACH` mục 8 ghi kết thúc 21/02/2027; đề cương là 28/02/2027.
- Lệnh TN1 ghi trong `experiments/README.md` thiếu `large-v3` (bản đang dùng làm dự phòng); script `exp1_stt.py` thì đã có sẵn.

### F. Báo cáo và bảo vệ — chưa bắt đầu

Viết báo cáo 4 chương (khung ở KE_HOACH mục 12), làm slide, luyện câu hỏi hội đồng (KE_HOACH mục 11 và phần cuối các file `GIAI_THICH_GIAI_DOAN_*.md`). Chương 1 đã có khảo sát sản phẩm tương tự.

### Thứ tự đề xuất

1. A3, A4, A5 (dứt điểm phần code; A1 đã xong).
2. Hỏi giảng viên về C1; song song vẽ D1–D4.
3. E6 (mẫu xin phép) → C2 + B3 cùng một buổi họp → C3 → C5.
4. E1, E2, E7, viết báo cáo song song.

## 6. Máy lag và chế độ nhẹ (đã làm 23/12)

Người dùng nói: *"chỉ đơn giản t k muốn chạy trên laptop vì nó khiến máy t khá lag cho tới thời điểm hiện tại"*. Đã thử tìm máy chủ miễn phí (Azure, Google Cloud, AWS) nhưng đăng ký không được và người dùng bảo *"thôi bỏ cuộc"*. **Đừng đề xuất lại hosting** trừ khi được hỏi.

**Đã làm** (người dùng đồng ý sau khi xác nhận không còn dùng dự án Docker nào khác):

| Thay đổi | File |
|---|---|
| Docker chỉ được dùng tối đa 3 GB RAM, 4 nhân (trước: 7,6 GB, 16 nhân). Áp dụng cho mọi dự án Docker trên máy; muốn bỏ thì xóa file, chạy `wsl --shutdown`, mở lại Docker | `%USERPROFILE%\.wslconfig` (ngoài repo) |
| LiveKit trong Docker chỉ bật khi gọi `docker compose --profile lan up -d` | `docker-compose.yml` |
| Bỏ `--reload`; tự mở Docker nếu đang tắt; chờ CSDL sẵn sàng rồi mới mở backend và worker; Docker lỗi thì báo và dừng | `start_web.bat` |
| Dừng cả PostgreSQL, Redis, LiveKit, rồi **hỏi** có tắt luôn Docker Desktop không (C / K) | `stop_web.bat` |

**Số đo thật (RAM trống trên máy 15,6 GB):**

| Tình huống | RAM trống | Docker chiếm |
|---|---|---|
| Tắt hết | 5,8 GB | 0 |
| Mở Docker, cấu hình cũ | 3,0 GB | 2,8 GB |
| Mở Docker, cấu hình mới | 3,3 GB | 2,5 GB |
| MeetFlow chạy đủ, cấu hình mới | 3,4 GB | 2,5 GB |
| `stop_web.bat`, giữ Docker | Gần như không đổi | 2,5 GB |
| `stop_web.bat`, tắt luôn Docker | 5,8 GB | 0 |

RAM trống dao động khoảng 0,3–0,5 GB theo Chrome, nên cột "Docker chiếm" đáng tin hơn.

**Kết luận cần nhớ:** PostgreSQL + Redis chỉ tốn khoảng 43 MB, backend + worker + web khoảng 0,4 GB; phần nặng là **bản thân Docker Desktop** (2,5 GB). Chỉ dừng container thì không lấy lại được RAM, phải thoát Docker. LiveKit chỉ tốn khoảng 15 MB nên tắt nó gần như không đỡ gì.

**Nếu người dùng vẫn thấy lag khi đang chạy:** hướng có tác dụng nhất là bỏ hẳn Docker, chạy PostgreSQL và Redis thẳng trên Windows, ước tính đỡ thêm khoảng 2,4 GB (chưa thử). Máy đã cài sẵn PostgreSQL 16 (dịch vụ `postgresql-x64-16`, đang tắt); Redis cần cài bản cho Windows; dữ liệu phải chuyển bằng `pg_dump`. Đây là đổi kiến trúc nên **phải hỏi trước**.

## 7. Kiến trúc và bản đồ code

```
React/Vite ──REST + WebSocket──► FastAPI ──► PostgreSQL (cổng 5433)
     │                              │ đẩy việc
     │ hình, tiếng                  ▼
     ▼                            Redis ──► Worker AI (RQ, mỗi lần 1 việc)
  LiveKit                                   ├─ nhận dạng: ElevenLabs → lỗi thì Whisper trên máy
  (Cloud hoặc Docker)                       └─ tóm tắt: Gemini 3.5 Flash → quá tải thì Flash-Lite
```

| Muốn sửa | Tìm ở |
|---|---|
| API | `backend/app/api/routes/` |
| Nghiệp vụ | `backend/app/services/` (`meeting`, `review`, `room`, `name_claim`, `block`, `notification`, `email`, `digest`) |
| Nhận dạng giọng nói | `backend/app/ai/stt/` (chọn bằng `STT_PROVIDER`) |
| Tóm tắt, trích việc | `backend/app/ai/extraction.py`, `ai/llm/`, `ai/postprocess/` (ghép tên, ngày tiếng Việt) |
| Việc chạy nền | `backend/app/workers/` (`jobs`, `online_jobs`, `recovery`) |
| Bảng CSDL | `backend/app/models/`, `backend/alembic/versions/` |
| Trang giao diện | `frontend/src/pages/` |
| Phòng họp | `frontend/src/components/room/`, `stores/call.ts`, `lib/roomTrackUploader.ts` |
| Thực nghiệm | `experiments/` |

**Chạy:** `start_web.bat` (Internet; tự mở Docker, mất khoảng 2 phút nếu Docker đang tắt) và `stop_web.bat` (hỏi có tắt luôn Docker không). Chạy trên máy: 3 cửa sổ theo README. Họp trong LAN: thêm `docker compose --profile lan up -d`. Sửa code backend xong phải tự khởi động lại backend. Trang `/status` cho biết phần nào đang chạy. Đổi `.env` hoặc code worker thì phải khởi động lại Worker AI.

## 8. Quyết định đã chốt — không tự ý đổi

Chi tiết ở `KE_HOACH_PHUONG_AN_B.md` mục 13–19. Những điểm dễ làm sai nhất:

- AI chỉ tạo **bản nháp**; người duyệt (trưởng nhóm hoặc người tải lên / chủ phòng) bấm mới thành việc thật.
- "Để em làm" mà không biết ai nói → **để trống người làm**. Online Meeting thì giao cho chính người nói.
- Tên lạ: người dùng **tự nhận tên**, hệ thống chỉ gợi ý, không tự gộp.
- Sửa / kéo / xóa thẻ: chỉ người làm, người tạo và trưởng nhóm.
- Phòng họp: tối đa 6 người, mỗi nhóm 1 phòng, chỉ ghi âm và ghi riêng từng người. Không chat, không biểu cảm, không nhắc "chưa ghi âm".
- Họp xong tự chuyển thành văn bản, nhưng **tóm tắt phải bấm tay**.
- Worker tắt giữa chừng → báo gián đoạn + nút Thử lại, **không tự chạy lại** (tốn tiền).
- Người bị xóa khỏi nhóm bị chặn; chỉ vào lại được khi được mời bằng email.
- Email: mỗi người tự tắt được, tổng kết lúc 18:00, ngày không có gì thì không gửi.
- **Bỏ F19** (xuất PDF / Word). **Không làm E2–E5** của KE_HOACH (hỏi đáp lịch sử họp, tách người nói bằng AI, dashboard, voice note), đưa vào "Hướng phát triển".
- Thực nghiệm: gán nhãn mù, temperature 0, khoảng tin cậy bootstrap 95%, dữ liệu giả lập không tính vào số liệu, không dùng PhoWhisper.

**Giao diện:** kính mờ, xanh dương, sáng / tối, chuyển động nhẹ, biểu tượng Lucide, font Be Vietnam Pro, Kanban kiểu Notion, phòng họp kiểu Google Meet.
- Dùng token trong `frontend/src/index.css` (`glass`, `btn-primary`, `brand-*`, `bg-elevated`, `bg-field`); không dùng màu thô như `bg-white`, sẽ hỏng ở chế độ tối.
- Không dùng làm mờ nền (`glass-blur`) cho phần tử lớn hoặc lặp lại, vì từng gây giật khi kéo thẻ.

## 9. Bẫy kỹ thuật đã gặp

- **Test treo rất lâu khi Redis tắt.** Mỗi lần gọi Redis thất bại mất khoảng 4 giây. Phải bật `docker compose up -d postgres redis` trước khi chạy `pytest`.
- Muốn test nhanh: chia test cho nhiều tiến trình, **mỗi tiến trình một CSDL riêng**. Hai lượt `pytest` dùng chung CSDL `meetflow_test` sẽ xóa dữ liệu của nhau. Chia 4 phần thì cả bộ mất khoảng 70 giây.
- Kiểm tra RAM trống trước khi bật Docker; dưới khoảng 3 GB thì báo người dùng trước.
- PostgreSQL của dự án ở cổng **5433**; 5432 dành cho bản cài sẵn trên Windows.
- **Trợ lý chạy trong ứng dụng Claude trên Windows: không bật Docker Desktop bằng công cụ Bash / PowerShell.** Windows chuyển thư mục mới trong `%LOCALAPPDATA%` vào vùng riêng của ứng dụng, Docker không dọn được file `docker-secrets-engine\engine.sock` và báo lỗi rồi thoát. Bật qua khung Terminal của người dùng (`docker desktop start`) thì bình thường. Gặp lỗi `engine.sock` thì đừng cài lại Docker.
- Chạy tay từng cửa sổ thì phải bật Docker xong rồi mới chạy worker, nếu không worker không chạy được (`start_web.bat` đã tự chờ). Nhìn trang `/status`.
- Trình duyệt trong ứng dụng Claude **chặn mic và camera**, nên phòng họp thật phải nhờ người dùng thử.
- Backend tắt thì Vite / Ngrok trả lỗi 500 rỗng; giao diện đã có câu báo riêng cho lỗi 5xx.
- Lint yêu cầu file component chỉ export component; hàm phụ để ở `frontend/src/lib/`.
- PowerShell trên máy là bản 5.1, không có `&&`.
- `backend/.env` còn hai dòng thừa `DEBUG` và `GROQ_API_KEY`, vô hại.

## 10. Câu mở đầu để dán cho model mới

```
Đọc docs/HANDOFF.md, CLAUDE.md và docs/PROJECT_STATUS.md trước khi làm gì.
Sau đó chạy git status để xem hiện trạng có khớp mục 3 của HANDOFF không.
Tóm tắt lại cho t trong 5 dòng: dự án đang ở đâu, việc nào đang dở, việc nào cần t quyết.
Chưa sửa code, chưa commit. Chỗ nào không rõ thì hỏi t.
```

Muốn lấy chi tiết cũ hơn (chỉ dùng được với Claude Code trên máy này): ghi nhớ dài hạn ở `%USERPROFILE%\.claude\projects\D--KLTN-DT2\memory\`, lịch sử chat là các file `.jsonl` ở thư mục cha của nó.
