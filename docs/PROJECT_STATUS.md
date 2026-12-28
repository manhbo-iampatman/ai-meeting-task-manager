# Trạng thái dự án: MeetFlow (khóa luận)

Cập nhật lần cuối: 2026-12-28

> **Chuyển model / phiên mới:** đọc [HANDOFF.md](HANDOFF.md) trước — tóm tắt hiện trạng, cách làm việc và toàn bộ việc còn lại (lập 23/12).

> **Cách dùng file này:** đây là "sổ theo dõi" của dự án — đọc ĐẦU TIÊN mỗi khi bắt đầu làm việc, cập nhật CUỐI mỗi lượt có thay đổi (việc đã xong, việc tiếp theo, quyết định mới). Chi tiết kỹ thuật vẫn nằm ở các file khác, ở đây chỉ ghi ngắn và trỏ tới.

## Hiện tại

- **Giai đoạn (theo kế hoạch khóa luận):** **Phần lập trình đã xong (02/12)** — sửa toàn bộ 13 mục rà soát logic, làm nốt F22–F25, bỏ F19; đợt rà soát đã gộp vào `main` (Pull Request #1, 02/12). Tiếp theo: GĐ7 Thực nghiệm (người làm khóa luận chọn "lập trình xong hết rồi mới thực nghiệm"); đề cương khóa luận đã nộp xong.
- **Trạng thái:** ĐANG THỰC HIỆN
- **Đang chờ người làm khóa luận:**
  1. Dùng link Internet (`start_web.bat`) hoặc mạng LAN để thử GĐ6 với nhóm bạn: nói bằng mic thật; một người nghe loa ngoài (tiếng vọng); tắt Wi-Fi/4G giữa buổi rồi bật lại (rớt mạng).
  2. (Tùy chọn) Điền `SMTP_USER` / `SMTP_PASSWORD` (mật khẩu ứng dụng Gmail) trong `backend/.env` nếu muốn email F23–F25 gửi thật; để trống thì chỉ ghi log.
  3. B6 và bước chấp nhận lời mời: **đã chạy thử tự động bằng mic giả 24/12, đạt** (`docs/RA_SOAT_LOGIC_01_12.md` phần E); người thật thử tay thì chưa, tùy chọn. Hai phát hiện thêm trong lúc thử (bấm F5 giữa buổi họp vẫn bị rời phòng; câu chữ màn hình chờ của người bị xóa) **đã sửa 28/12** và đã chạy thử lại trên giao diện thật — `docs/RA_SOAT_LOGIC_01_12.md` phần F. Cùng ngày sửa nốt A3, A4, A5 và lỗi "người bị xóa vẫn thấy nội dung cũ" ở trang nhóm / bảng / cuộc họp (phần G). Hai đợt sửa ngày 28/12 **đã commit + push lên `dev`** (`7fcae0a` và commit tài liệu ngay sau đó); `main` chưa gộp.
  *(Đề cương khóa luận đã hoàn thiện và nộp xong — không còn chờ nộp).*

## Tiến độ theo kế hoạch khóa luận (`KE_HOACH_PHUONG_AN_B.md` mục 8)

| GĐ | Nội dung | Lịch dự kiến | Thực tế | Tài liệu |
|---|---|---|---|---|
| 0 | Chuẩn bị, khung dự án | 16–22/11/2026 | ✅ Xong 15/11 | GIAI_THICH_GIAI_DOAN_0.md |
| 1 | Phân tích thiết kế | 23–29/11/2026 | ◐ Đã khảo sát sản phẩm tương tự. **Chưa có** use case, ERD, sơ đồ tuần tự, wireframe (cần cho Chương 3) | KHAO_SAT_SAN_PHAM_TUONG_TU.md |
| 2 | Quản lý công việc (F01–F08) | 30/11–20/12/2026 | ✅ Xong 15/11; nâng cấp Google Login + mời email chờ xác nhận (22/11) | GIAI_THICH_GIAI_DOAN_2.md |
| 3 | Chuyển giọng nói (F09–F12) | 21/12/2026–03/01/2027 | ✅ Xong 17/11; nâng cấp Whisper `large-v3`, tiền xử lý âm thanh trong RAM & sửa chính tả AI (23/11) | GIAI_THICH_GIAI_DOAN_3.md |
| 4 | Tóm tắt, trích việc (F13–F16) | 04–17/01/2027 | ✅ Xong 17/11 (so sánh Qwen/Ollama: mới có code, chưa chạy mô hình thật) | GIAI_THICH_GIAI_DOAN_4.md |
| 5 | Duyệt, đẩy lên bảng (F17–F21) | 18–24/01/2027 | ✅ Xong 18/11 (trừ F19) | GIAI_THICH_GIAI_DOAN_5.md |
| 6 | Online Meeting (F26–F29) | thêm 18/11 | ◐ Code xong 20/11; mở chạy qua LAN & Internet (22/11), tối ưu thu âm di động / LiveKit / `vite preview` (23/11); còn thử mic thật / tiếng vọng / rớt mạng | GIAI_THICH_GIAI_DOAN_6.md, HUONG_DAN_TEST_ONLINE.md |
| 7 | Thực nghiệm (Chương 4) | 25–31/01/2027 | ◐ Bộ công cụ đo xong 19/11 (bổ sung `large-v3` vào `exp1_stt.py` 23/11); **chưa có cuộc họp thật nào** | experiments/README.md |
| 8 | Hoàn thiện | 01–07/02/2027 | ◐ Đã rà soát bảo mật (20/11) + xác thực Google OAuth2 (22/11) | KE_HOACH mục 18 |
| 9 | Báo cáo, bảo vệ | 08–21/02/2027 | Chưa bắt đầu | KE_HOACH mục 11–12 |

→ Phần lập trình đi sớm khoảng 2 tháng so với lịch. Đã có đường link Internet để mời nhóm bạn họp từ xa thu dữ liệu cho **GĐ7**.

## Đối chiếu với quy trình 10 giai đoạn (`CLAUDE.md`)

| # | Giai đoạn | Trạng thái | Bằng chứng / còn thiếu |
|---|---|---|---|
| 1 | Yêu cầu | ĐÃ HOÀN THÀNH | TONG_QUAN_DE_TAI.md; KE_HOACH mục 1, 4, 13–17 |
| 2 | Kiến trúc | ĐÃ HOÀN THÀNH | KE_HOACH mục 2–3; GIAI_THICH_GIAI_DOAN_0.md; HUONG_DAN_TEST_ONLINE.md |
| 3 | Database | ĐÃ HOÀN THÀNH (trong code) | 12 migration Alembic (`backend/alembic/versions`). KE_HOACH mục 5 mới là bản nháp → thiếu ERD cho báo cáo |
| 4 | Giao diện | ĐÃ HOÀN THÀNH (trong code) | Lựa chọn giao diện 18/11, 20/11, 22/11 và 23/11 (nút Google gốc, hộp thoại đổi họ tên, thẻ xác nhận lời mời, nút gạt Khử ồn mạnh, nút sửa chính tả bằng AI). Thiếu wireframe cho báo cáo |
| 5 | Thiết lập dự án | ĐÃ HOÀN THÀNH | README, .gitignore, backend/.env.example, scripts (`setup_lan.py`, `setup_web.py`, `start_web.bat`, `stop_web.bat`), lint frontend (oxlint). Thiếu lint backend (ruff) |
| 6 | Lập trình | ĐÃ HOÀN THÀNH (02/12) | F22–F25 xong; F19 bỏ khỏi phạm vi (người làm khóa luận: "hiện tại không cần"); E2–E5 để "Hướng phát triển" |
| 7 | Bảo mật | ĐANG THỰC HIỆN | KE_HOACH mục 18; xác thực chéo `aud` + `email_verified` cho Google OAuth2 (22/11); còn tồn tại ở "Vấn đề đang mở" |
| 8 | Kiểm thử | ĐANG THỰC HIỆN | 458 test tự động đạt (28/12: thêm 4 test cho cờ `blocked` và 4 test cho email; 450 chạy lại 23/12; lần đầu 02/12, sau F22–F25; trước đó 438 sau rà soát; 01/12: 396); trước đó 213 test (23/11); thử điện thoại thật Phương án B (22/11); người làm khóa luận đã dùng thử qua Internet & Google Login (22/11). Chưa có TEST_REPORT |
| 9 | Triển khai | ĐANG THỰC HIỆN (phục vụ test/demo) | Chạy được cả trong LAN (`setup_lan.py`) và mở qua Internet bằng Ngrok domain cố định + LiveKit Cloud miễn phí + đóng gói `vite preview` (`setup_web.py`, `start_web.bat`); đưa hẳn backend lên cloud 24/7 là tùy chọn |
| 10 | Bảo trì | Không áp dụng | Sản phẩm khóa luận |

## Tính năng

Mức xác minh: **Đã viết** < **Đã build** < **Đã chạy thử** < **Đã kiểm thử** (test tự động / kịch bản) < **Đã thử trên thiết bị thật** < **Người làm khóa luận đã dùng thử**.

| Mã | Tính năng | Trạng thái | Mức xác minh |
|---|---|---|---|
| F01–F08 | Tài khoản (Email/Mật khẩu + Google Login), đổi họ tên hiển thị, nhóm (mời link + mời email chờ Chấp nhận/Từ chối), bảng Kanban kéo-thả realtime, lọc, thông báo | ✅ | Đã kiểm thử; đã dùng thử (sửa quyền kéo thẻ 18/11; thêm Google Login + mời email chờ xác nhận 22/11) |
| F09–F12 | Tải / ghi âm, chuyển giọng nói — **bộ nhận dạng cắm-rút (01/12): mặc định ElevenLabs Scribe v3 (đám mây, gửi kèm tên thành viên), lựa chọn Gemini Transcribe, dự phòng Whisper `large-v3` trên máy** — nghe lại, sửa bản ghi & nút thủ công `✨ Sửa lỗi chính tả bằng AI` | ✅ | Đã kiểm thử (nâng cấp `large-v3`, tiền xử lý âm thanh trong RAM bảo toàn file gốc, nút sửa chính tả AI `gemini-3.5-flash-lite` tách biệt pipeline Chương 4 — 23/11; ElevenLabs + dự phòng Whisper: 12 test mới, chạy thật tải file + khóa sai → dự phòng, 3 track Online Meeting — 01/12); đã dùng thử |
| F13–F16 | Tóm tắt, trích việc, ghép tên, chuẩn hóa ngày (Gemini + mô hình dự phòng) | ✅ | Đã kiểm thử; đã dùng thử |
| F17, F18 | Màn hình duyệt, đẩy lên bảng; truy vết thẻ ↔ cuộc họp | ✅ (F18: phần truy vết) | Đã kiểm thử; đã dùng thử |
| F19 | Xuất biên bản PDF / Word | Bỏ khỏi phạm vi (02/12) | — |
| F20, F21 | Giao việc theo tên; tự nhận tên, trưởng nhóm hoàn tác | ✅ | Đã kiểm thử; đã dùng thử (góp ý → ẩn danh sách sau khi nhận 18/11) |
| F22 | Sao chép tin nhắn kết quả để dán Zalo (gom việc theo người, có hạn + link nhóm) | ✅ (02/12) | Đã chạy thử trên giao diện (nút Sao chép) |
| F23–F25 | Email báo việc mới khi đẩy từ cuộc họp / chuông + email "X đã hoàn thành" / email tổng kết 18:00 cho trưởng nhóm; công tắc "Nhận email thông báo" trong hồ sơ | ✅ (02/12) | Đã kiểm thử (12 test); đã chạy thử trên giao diện (chuông, công tắc). **Chưa gửi thật qua Gmail** (chưa cấu hình SMTP → chỉ ghi log) |
| F26–F29 | Online Meeting: phòng họp, ghi âm từng người (mở khóa `AudioContext` di động, chunk 5s `64 kbps`, nút gạt `Khử ồn mạnh`), bản ghi có tên người nói, lọc tiếng vọng, giao việc cho người nói | ✅ | Đã kiểm thử (nâng cấp thu âm di động & kết nối LiveKit bền vững 23/11); đã thử laptop + điện thoại bằng file giọng (cuộc họp 14: 21 câu, 0 gán nhầm). **Chưa thử mic thật, tiếng vọng thật, rớt mạng** |
| — | Giao diện phòng kiểu Google Meet (giơ tay, ghim) | ✅ | Đã chạy thử trên trình duyệt; bạn đã xem trên điện thoại bản trước |
| — | Phương án B: cuộc họp chạy tiếp khi chuyển trang, ô thu nhỏ, giữ màn hình sáng | ✅ | Đã chạy thử trên trình duyệt; **người làm khóa luận đã thử trên điện thoại thật (22/11)** |
| — | Mở Online Meeting qua Internet (Ngrok domain cố định + LiveKit Cloud + đóng gói `vite preview`, giữ AI/GPU trên laptop) | ✅ | Đã kiểm thử; đóng gói `vite preview` giảm >95% request Ngrok & giữ kết nối HTTP/TLS bền vững tới LiveKit Cloud (23/11); **người làm khóa luận đã mở web & đăng nhập 2 tài khoản Gmail qua Internet (22/11)** |
| E1 | Ghi âm trực tiếp, lưu tạm, tự tải lên khi có mạng | ✅ | Đã kiểm thử |
| E2–E5 | Hỏi đáp lịch sử họp, tách người nói bằng AI, dashboard, voice note giao việc | Ý tưởng mở rộng | — |

## Quyết định đã chốt (ghi ngắn — chi tiết ở tài liệu được trỏ tới)

- 16/11 — Chỉ người tổ chức cuộc họp bắt buộc có tài khoản; F20–F25 → KE_HOACH mục 13.
- 17/11 — Quy tắc trích việc (người nói tự nhận → để trống, hạn mơ hồ → ước lượng), mô hình Gemini dự phòng khi quá tải → KE_HOACH mục 14; GIAI_THICH_GIAI_DOAN_4.
- 17/11 — F21 đổi thành "tự nhận tên" (ý tưởng của người làm khóa luận) → KE_HOACH mục 15.
- 17–18/11 — Quyền duyệt, đẩy lại, quyền sửa thẻ (người làm + người tạo + trưởng nhóm) → KE_HOACH mục 16.
- 18/11 — Online Meeting: demo trong LAN, bắt buộc tài khoản, tối đa 6 người, ghi âm riêng từng người, chứng chỉ tự ký bằng OpenSSL → KE_HOACH mục 17.
- 18/11 — Giao diện: kính mờ, màu xanh dương, sáng / tối, Kanban kiểu Notion → commit 65e07f0.
- 19/11 — Phương pháp thực nghiệm: gán nhãn mù, temperature 0, khoảng tin cậy bootstrap, dữ liệu giả lập không tính vào số liệu → experiments/README.md; GIAI_THICH_GIAI_DOAN_6 mục 12.
- 20/11 — Phòng họp kiểu Google Meet (giơ tay, ghim; không reaction, không chat) → GIAI_THICH_GIAI_DOAN_6 mục 13; KE_HOACH mục 17.
- 20/11 — Phương án B: cuộc họp chạy tiếp khi chuyển trang trên cả laptop và điện thoại, Quay lại = thu nhỏ, giữ màn hình sáng → GIAI_THICH_GIAI_DOAN_6 mục 14.
- 20/11 — Bảo mật: tự xác định loại file ghi âm, "vé" nghe ghi âm riêng, token không nằm trên link, chặn dò mật khẩu, bắt buộc JWT_SECRET mạnh → KE_HOACH mục 18.
- 21–22/11 — Đề cương khóa luận theo mẫu của khoa (đã nộp xong): tên đề tài giữ nguyên; kế hoạch theo lộ trình 14 tuần, thêm 2 tuần cho Online Meeting (25/01–07/02/2027); **kết thúc 28/02/2027** (22/11: viết báo cáo song song với kiểm thử 15–21/02, tuần cuối 22–28/02 hoàn thiện báo cáo, slide, xin nhận xét GVHD, chuẩn bị bảo vệ; lịch trong KE_HOACH mục 8 vẫn ghi 21/02/2027); có chữ ký chữ M (`docs/chu_ky_M.png`); thực nghiệm nhận dạng giọng nói **không ghi PhoWhisper**, chỉ so sánh các cỡ Whisper; bố cục 4 chương theo KE_HOACH mục 12.
- 22/11 — Xác nhận Phương án B chạy ổn trên điện thoại thật; giữ Qwen/Ollama cho thực nghiệm GĐ7; đổi `GEMINI_API_KEY` trong `backend/.env` sang gói Paid và giữ nguyên mô hình chính `gemini-3.5-flash` (dự phòng `gemini-3.5-flash-lite`).
- 22/11 — Mở truy cập từ xa qua Internet phục vụ test họp thật (Ngrok domain cố định + LiveKit Cloud miễn phí, giữ nguyên PostgreSQL + GPU RTX 3050 trên laptop; chuyển qua lại 1 lệnh `scripts/setup_web.py` ↔ `scripts/setup_lan.py`, bật/tắt nhanh `start_web.bat` / `stop_web.bat` → `docs/HUONG_DAN_TEST_ONLINE.md`).
- 22/11 — Thêm Đăng nhập bằng Google song song với Email/Mật khẩu (dùng nút gốc của MeetFlow + `initTokenClient` để không lỗi giao diện tối và di động, tự lấy ảnh đại diện Gmail, gộp tài khoản trùng email, cho đổi Họ tên hiển thị ở thanh trên cùng); đổi "Thêm bằng email" thành gửi lời mời qua Thông báo để người được mời bấm Chấp nhận / Từ chối rồi mới vào nhóm.
- 23/11 — Nâng cấp chất lượng nhận dạng & độ ổn định họp qua Internet: chuyển mặc định sang Whisper `large-v3` (`int8_float16` trên RTX 3050 4GB, tự động nhả VRAM trước khi gọi Ollama, bổ sung `large-v3` vào `exp1_stt.py`, lọc handle tiếng Anh khỏi `hotwords` và gọt từ lặp liên tiếp ≥ 3 lần); tiền xử lý âm thanh trực tiếp trong RAM (`audio_preprocess.py`: cắt ù trầm ~80 Hz, cổng nhiễu + AGC + nén mềm, bù dải cao cho mic đục) bảo toàn 100% file gốc trên đĩa cho bộ lọc tiếng vọng; giữ kết nối HTTP/TLS bền vững tới LiveKit Cloud + đóng gói `vite preview --mode web` trong `start_web.bat` giảm >95% số request qua Ngrok Free; mở khóa đồng bộ `AudioContext` khi chạm trên điện thoại + tăng khúc ghi âm lên 5s ở `64 kbps` + nút gạt `Khử ồn mạnh`; bổ sung nút thủ công `✨ Sửa lỗi chính tả bằng AI` (`gemini-3.5-flash-lite`, giữ nguyên 100% người nói và mốc thời gian, tách biệt hoàn toàn với pipeline chấm điểm Chương 4).

- 01/12 — **Bộ nhận dạng giọng nói "cắm-rút"** (người làm khóa luận: "không cố định ở model free mà trải nghiệm hơi tệ"): chọn bằng `STT_PROVIDER` trong `backend/.env` (cấu hình chung); **mặc định ElevenLabs Scribe v3** (10.000 credit miễn phí, rẻ hơn Gemini ~30%, gửi tên thành viên làm từ khóa); Gemini Transcribe là lựa chọn thứ hai; **đám mây lỗi → tự chạy Whisper trên máy**, trang cuộc họp hiện cảnh báo → KE_HOACH mục 19; GIAI_THICH_GIAI_DOAN_3 mục 9.

- 02/12 — Lập trình xong hết rồi mới thực nghiệm. **Bỏ F19** (xuất PDF/Word); làm **F22–F25**: email có công tắc tắt trong hồ sơ (mặc định bật, chuông trong app vẫn giữ), tổng kết gửi trưởng nhóm lúc **18:00**, ngày không có gì thì không gửi; **không làm** E2–E5 → KE_HOACH mục 13.
- 02/12 — Gộp `dev` vào `main` bằng Pull Request #1 (merge commit `52132db`) sau đợt rà soát logic.
- 23/12 — Chế độ nhẹ cho laptop: Docker giới hạn 3 GB RAM / 4 nhân (`.wslconfig`, áp dụng cả máy), LiveKit trong Docker chỉ bật ở chế độ LAN (`docker compose --profile lan up -d`), `start_web.bat` tự mở Docker và không còn `--reload`, `stop_web.bat` dừng cả CSDL và hỏi có tắt luôn Docker không → HANDOFF mục 6.

## Việc tiếp theo

1. **(Bạn)** Bật `start_web.bat` (hoặc chế độ LAN) để thử GĐ6 trên thiết bị thật với nhóm bạn: nói bằng mic thật; một người nghe loa ngoài (tiếng vọng); tắt Wi-Fi/4G giữa buổi rồi bật lại (rớt mạng).
2. **(Bạn)** Báo giảng viên hướng dẫn việc chuyển nhận dạng giọng nói sang dịch vụ đám mây (đề cương chỉ ghi so sánh các cỡ Whisper); xem trang Usage của ElevenLabs để biết 10.000 credit đủ bao nhiêu phút.
3. Sửa khớp việc bỏ PhoWhisper / chuyển STT sang ElevenLabs trong tài liệu thực nghiệm (TN1 so sánh những bộ nào — cần chốt).
4. GĐ7: thu 10–20 cuộc họp thật (3–15 phút), gán nhãn mù theo `experiments/README.md` mục 2.1; cài Ollama và chạy Qwen thật.
5. GĐ1 cho báo cáo (Chương 3): use case, ERD, sơ đồ tuần tự "ghi âm → công việc", wireframe — vẽ từ code đang có.
6. GĐ8: các điểm bảo mật còn tồn tại (bên dưới); viết báo cáo kiểm thử (`TEST_REPORT`).
7. GĐ9: viết báo cáo, slide, luyện câu hỏi hội đồng.

## Rủi ro / vấn đề đang mở

- **Đã commit + push lên `dev` (23/12), `main` chưa gộp:** đợt F22–F25 (`21e2122`) và chế độ nhẹ + `docs/HANDOFF.md` (commit ngay sau đó). Khi tới mốc thì gộp vào `main` bằng Pull Request. Migration `a7d4e8b2c915` đã chạy trên CSDL dev.
- **2 lỗi nhỏ trong phần email (tìm thấy 23/12) — đã sửa 28/12:** email tổng kết 18:00 mất cả ngày nếu CSDL lỗi đúng lúc gửi; tiêu đề có dấu xuống dòng làm hỏng cả lượt gửi. Có test tự động; chưa thử với Gmail thật vì chưa cấu hình SMTP → `docs/RA_SOAT_LOGIC_01_12.md` phần G.
- **Còn tồn tại sau đợt sửa 28/12 (nhỏ, chưa sửa):** người bị xóa lúc đang ở trang chủ vẫn thấy thẻ nhóm tới khi trang tải lại; trưởng nhóm xóa cả nhóm thì thành viên đang xem không được báo; email tổng kết chưa tách lỗi theo từng nhóm → cuối phần G của file rà soát.
- **Máy lag khi chạy MeetFlow:** đã làm "chế độ nhẹ" 23/12 (Docker tối đa 3 GB, bỏ `--reload`, `stop_web.bat` hỏi tắt luôn Docker). Đo thật: tắt hết thì RAM trống về 5,8 GB, đang chạy còn 3,4 GB; phần nặng nhất là bản thân Docker Desktop (2,5 GB) → HANDOFF mục 6.
- **Vercel (hỏi 30/11):** chỉ phần giao diện (frontend) lên Vercel được; backend + worker AI (GPU) + PostgreSQL + Redis vẫn phải chạy trên laptop qua Ngrok → chờ người làm khóa luận chọn phương án.
- **Thử `gemini-3.5-transcribe` (01/12, bản Preview, gọi qua API `interactions` v1beta):** trên cuộc họp mẫu 85 giây (giọng máy đọc), sau khi quy đổi số ↔ chữ: Gemini sai 2/239 từ (WER 0,84%, ~4–6 giây) so với Whisper `large-v3` trên máy sai 7/239 từ (WER 2,93%, 22 giây gồm nạp mô hình; chạy không kèm gợi ý tên thành viên). Chưa thử giọng người thật; chưa quyết có đưa vào thực nghiệm / hệ thống không (đề cương chỉ ghi so sánh các cỡ Whisper; gửi âm thanh sang Google). Đã soạn 4 kịch bản tự đọc (`experiments/KICH_BAN_TU_DOC.md`, bản chuẩn ở `experiments/data/tu_doc/kbN/reference.txt`).
- **Thử giọng thật (01/12, người làm khóa luận tự đọc 4 kịch bản, ghi âm điện thoại, 498 từ):** Whisper `large-v3` (không gợi ý tên) sai 124 từ (~25%), gemini-3.5-transcribe sai 43 từ (~9%). Whisper yếu ở thanh điệu ("tiến độ"→"tiền đồ", "xong"→"sống") và thuật ngữ tiếng Anh (Kanban, FastAPI, PostgreSQL, merge); Gemini đúng gần hết thuật ngữ. Một phần lỗi của cả hai là chỗ đọc lệch kịch bản (hai bên cùng "nghe" giống nhau) → số thật thấp hơn một chút. **Phát hiện:** ở cuối `file_1` Whisper sinh câu ảo giác "Hãy subscribe cho kênh…" thay cho câu thật; bộ lọc ảo giác xóa câu bịa nhưng **mất luôn ~13 từ thật** → cần ghi vào Hạn chế / tìm cách xử lý. Kết quả lưu ở `experiments/data/tu_doc/results/` (không đưa lên git). Mẫu nhỏ (1 người, đọc theo kịch bản).
- **Thêm ElevenLabs Scribe (01/12, cùng 4 file, 498 từ):** `scribe_v3` 8,43% (42 lỗi) ≈ Gemini 8,63% (43); `scribe_v2` 10,84%; Whisper 24,90%. ElevenLabs trả mốc thời gian từng chữ **và vẫn nhận danh sách từ khóa cùng lúc** (Gemini thì không): gợi ý 16 từ (tên thành viên + thuật ngữ) giảm lỗi kb1+kb2 từ 32 → 28 (sửa đúng Vite, FastAPI). Mỗi file 3–6 giây. Giá công bố ~$0,20/giờ (+20% khi dùng từ khóa). Phần lớn lỗi còn lại của Gemini/ElevenLabs trùng nhau → là chỗ đọc lệch kịch bản. → Đã chọn ElevenLabs làm mặc định và làm xong khung cắm-rút (01/12, xem Quyết định).
- **Dữ liệu thực nghiệm:** cần người thật tham gia họp và tự gõ đáp án → tốn thời gian nhất, nên bắt đầu sớm (nay đã có link Internet để mời nhóm bạn họp từ nhà).
- **Hạn mức Gemini API:** đã đổi sang API key gói Paid ngày 22/11 (với `gemini-3.5-flash` / `3.5-flash-lite`); vẫn giữ cơ chế lưu đệm kết quả phòng trường hợp chạm giới hạn tốc độ khi chạy TN2–TN4.
- **So sánh PhoWhisper:** ngày 20/11 bạn nói "thôi ko cần so sánh", và đề cương (21/11) đã bỏ PhoWhisper; nhưng KE_HOACH mục 3, 7 và `experiments/README.md` (TN1) vẫn ghi có → cần sửa cho khớp.
- **Lịch:** đề cương kết thúc 28/02/2027 (như các bạn cùng lớp), còn KE_HOACH mục 8 vẫn ghi 21/02/2027 → nên sửa KE_HOACH cho khớp đề cương.
- **Bảo mật còn tồn tại** (KE_HOACH mục 18): token đăng nhập sống 7 ngày, chưa thu hồi được; chưa rà soát pháp lý dữ liệu cá nhân (Nghị định 13/2023/NĐ-CP / Luật Bảo vệ dữ liệu cá nhân, việc gửi bản ghi họp sang Gemini); backend chưa có lint (ruff); thư viện chưa ghim phiên bản; chưa có CI.
- **Giới hạn của web** (đã ghi vào Hạn chế, GIAI_THICH_GIAI_DOAN_6 mục 11): điện thoại không chia sẻ màn hình được; chuyển sang ứng dụng khác / khóa máy có thể ngừng thu mic; trình duyệt nhúng trong Zalo/Messenger chặn Google OAuth (đã hiện hướng dẫn mở bằng Chrome/Safari); chế độ họp qua Internet vẫn cần laptop máy chủ đang bật.
- **Rà soát logic 01/12** (`docs/RA_SOAT_LOGIC_01_12.md`): **đã sửa (01/12)** — từ chối quyền micro → giờ có hướng dẫn bật lại theo thiết bị ở màn hình chờ + trong phòng, nút mic bấm mở hướng dẫn, cảnh báo khi phòng đang ghi âm; cuộc họp kẹt khi worker tắt giữa chừng → worker khởi động lại tự chuyển sang "bị gián đoạn — bấm Thử lại / Tóm tắt lại"; người bị xóa vào lại bằng link cũ → danh sách chặn của nhóm, mời lại bằng email thì gỡ chặn (migration `e5b7d2c40a18`). **Đã sửa tiếp (02/12):** lỗi nhận dạng một người trong Online Meeting giờ có cảnh báo + nút "Thử lại phần của …" (migration `f3c9a1d27b55`); bấm Tóm tắt khi worker bận hiện "Đang chờ đến lượt" thay vì báo nhầm "Gemini chậm"; nhãn Whisper dự phòng không còn lấy theo người cuối. **Đã sửa nốt (02/12):** 7 điểm nhỏ B6–B12 (gửi ghi âm thử lại mãi, nút xóa bảng/cột cho thành viên, lỗi trong cửa sổ thẻ, sửa ngày họp + tự tính lại hạn chót, nhắc tạo bảng, trang /status kiểm tra worker & LiveKit, dọn phần thừa). **Toàn bộ đợt rà soát đã sửa**; mục B6 đã chạy thử tự động bằng mic giả 24/12 (đạt); 2 phát hiện mới lúc thử đã sửa 28/12 (phần F của file rà soát).
- **Chi phí nhận dạng trên đám mây:** Online Meeting ghi riêng từng người, mỗi file dài cả buổi (kể cả lúc tắt mic) → 6 người × 60 phút ≈ 6 giờ âm thanh ≈ $1,2–1,5 với ElevenLabs. Chưa cắt đoạn im lặng trước khi gửi. Âm thanh rời khỏi máy → cần báo người tham gia; đặt `STT_PROVIDER=local` nếu muốn giữ hoàn toàn trên máy.
- **Dữ liệu thử trong máy:** các nhóm/cuộc họp nháp tạo lúc kiểm tra có thể xóa trước khi quay demo (01/12 thêm cuộc họp 21 "[Thử ElevenLabs]" và 22 "[Thử dự phòng Whisper]" trong nhóm "test"; 23–24/12 thêm nhóm "Thử B6 (23/12)" với cuộc họp 29, 62, 63). Tài khoản test nằm trong `experiments/data/fake_mic/tai_khoan_test.txt` (không đưa lên git).
