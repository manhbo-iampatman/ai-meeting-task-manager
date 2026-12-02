# Rà soát logic chưa hoàn thiện (01/12/2026)

Lần rà soát đầu chỉ kiểm tra và báo cáo. Cùng ngày đã **sửa mục A, B1, B2** theo phương án người dùng chọn — xem phần **C** cuối file. Mục "Đã kiểm chứng" ghi rõ cách xác minh.

## A. Từ chối quyền micro → không biết bật lại ở đâu (đã tái hiện được · ✅ đã sửa, xem C1)

**Cách thử:** trình duyệt thử của Claude chặn micro sẵn (`navigator.permissions` báo `denied`), giống hệt người dùng bấm "Chặn" khi trình duyệt hỏi.

| Chỗ | Hiện tại | Vấn đề |
|---|---|---|
| Màn hình chờ vào phòng (`frontend/src/pages/RoomPage.tsx:265`) | Nút **Micro vẫn sáng như đang bật**; dòng lỗi nằm tít bên dưới: *"Không mở được mic / camera: Permission denied. Bạn vẫn vào phòng được, rồi bật lại sau."* | Câu lỗi có tiếng Anh; **không chỉ chỗ bật lại**; nút mic hiển thị sai trạng thái |
| Trong phòng — nút mic (`components/room/RoomControls.tsx:102`, `MiniCall.tsx:188`) | Bấm "Bật mic" → **không có gì xảy ra**, không thông báo, không lỗi trong console | Lỗi bị nuốt mất: `useTrackToggle` có tham số `onDeviceError` nhưng MeetFlow không dùng |
| Trong phòng — lúc vào (`components/room/ActiveCall.tsx:91`) | Lỗi mở mic bị bỏ qua có chủ ý ("bấm bật lại sau") | Nhưng bấm bật lại thì cũng không được (dòng trên) → người dùng kẹt |
| Phòng đang ghi âm mà mic bị chặn (`hooks/useRoomRecorder.ts`) | Máy ghi vẫn chạy, ghi ra khoảng lặng | Lời người đó **không được ghi** mà không ai biết *(suy ra từ code, chưa chạy thử)* |
| Ghi âm trực tiếp (`hooks/useRecorder.ts:14`) | Báo *"Bạn đã chặn quyền dùng micro. Bấm biểu tượng 🔒 trên thanh địa chỉ để cho phép rồi thử lại."* | **Đã ổn** — dùng câu này làm mẫu cho phòng họp |

**Đề xuất sửa:**
1. Màn hình chờ: phát hiện mic bị chặn → khung vàng ngay cạnh nút Micro: *"Trình duyệt đang chặn micro"* + hướng dẫn theo thiết bị (máy tính Chrome/Edge: bấm 🔒 bên trái thanh địa chỉ → Micro → Cho phép; Android: 🔒 → Quyền → Micro; iPhone Safari: **aA** → Cài đặt trang web → Micro) + nút **"Tải lại trang"**. Nút Micro hiện đúng là đang tắt.
2. Trong phòng: bấm mic mà bị chặn → hiện hộp hướng dẫn như trên (cả ô thu nhỏ). Thanh trên cùng có nhãn đỏ *"Micro đang bị chặn"* bấm vào xem cách bật.
3. Phòng đang ghi âm mà mic bị chặn → cảnh báo rõ *"Phòng đang ghi âm nhưng micro của bạn bị chặn — lời bạn nói sẽ không được ghi"*.
4. Trình duyệt báo đã cho phép lại (sự kiện đổi quyền) → báo cho người dùng, không cần tải lại trang (nếu trình duyệt hỗ trợ). *Người dùng chọn: chỉ báo, KHÔNG tự bật mic — họ tự bấm khi sẵn sàng.*

## B. Các logic khác chưa hoàn thiện

Mức độ: 🔴 nghiêm trọng · 🟡 trung bình · ⚪ nhỏ · ✅ đã sửa (xem phần C).

| # | Mức | Vấn đề | Người dùng gặp gì | Đã kiểm chứng |
|---|---|---|---|---|
| 1 | 🔴 ✅ | **Cuộc họp kẹt mãi** ở "Đang chờ / Đang chuyển giọng nói / AI đang tóm tắt" khi worker AI bị tắt, sập, mất điện giữa chừng — không có giới hạn thời gian, không có bước dọn việc dở khi worker khởi động lại (`backend/app/workers/worker.py`) | Thanh tiến độ đứng yên; nút Thử lại / Tóm tắt / Sửa bản ghi bị khóa (API trả 409 *"đang được xử lý"*, `routes/meetings.py:266`); lối thoát duy nhất là **xóa cuộc họp** (mất file ghi âm) | Đọc code ✅; ảnh cuộc họp #24 đứng ở 5% hôm nay khớp với lỗi này |
| 2 | 🔴 ✅ | **Người bị trưởng nhóm xóa vẫn vào lại được** nhóm và phòng họp bằng link mời cũ: `/join` không kiểm tra danh sách chặn (`routes/workspaces.py:177`); danh sách chặn chỉ có ở phòng đang mở và chỉ xét người *chưa* là thành viên (`services/room_service.py:186`) | Câu báo "không thể vào lại phòng họp này" không đúng trừ khi trưởng nhóm tự nhớ bấm "Đổi mã mời" | Đọc code ✅ |
| 3 | 🟡 | **Online Meeting: lỗi nhận dạng ghi âm của một người bị bỏ qua im lặng** — chỉ ghi log, cuộc họp vẫn "Đã có bản ghi" (`workers/online_jobs.py:247, 323, 379`) | Bản ghi thiếu hẳn lời người đó, không cảnh báo, không nút bổ sung | Đọc code (Claude con) |
| 4 | 🟡 | **"AI đang tóm tắt" hiện ngay cả khi việc còn xếp hàng** (bấm Tóm tắt là đổi thẳng sang `summarizing`, `services/meeting_service.py:364`) | Worker đang bận / chưa bật → sau 20 giây báo "Gemini đang trả lời chậm…" — sai nguyên nhân | Đọc code (Claude con) |
| 5 | ⚪ | **Nhãn "đã dùng Whisper dự phòng" của Online Meeting lấy theo người cuối cùng** (`online_jobs.py:241`) — lỗi mới từ bản sửa 01/12 | Có người phải dùng dự phòng mà trang không cảnh báo, hoặc ngược lại | Đọc code ✅ |
| 6 | ⚪ | **Gửi ghi âm phòng họp thử lại mãi** khi bị 403 (đã bị xóa khỏi nhóm) / 409 (`lib/roomTrackUploader.ts:154`) | Trình duyệt cứ 15 giây thử lại; hộp "Rời trang?" luôn bật | Đọc code (Claude con) |
| 7 | ⚪ | **Nút "Xóa bảng", "Xóa cột" hiện cho mọi thành viên** nhưng chỉ trưởng nhóm được xóa (`pages/BoardPage.tsx:114`, `routes/boards.py:101`) | Thành viên bấm → lỗi 403 | Đọc code ✅ |
| 8 | ⚪ | **Cửa sổ thẻ công việc không báo lỗi** khi xóa thẻ / gửi / xóa bình luận thất bại (`board/TaskModal.tsx:41`) | Bấm mà không thấy gì | Đọc code (Claude con) |
| 9 | ⚪ | **Không sửa được ngày họp** trên giao diện (API có, giao diện chỉ có "Đổi tên") | Chọn sai ngày lúc tải lên → mọi hạn "thứ Sáu tuần sau" tính sai | Đọc code (Claude con) |
| 10 | ⚪ | **Nhóm chưa có bảng nào** → nút "Đẩy lên bảng" bị khóa không giải thích (`meeting/ExtractedTasksView.tsx:681`) | Không biết phải tạo bảng trước | Đọc code (Claude con) |
| 11 | ⚪ | **Trang Trạng thái hệ thống không kiểm tra worker AI và LiveKit** (`routes/health.py:47`) | Worker tắt (nguyên nhân mục 1) mà trang vẫn báo "mọi thứ chạy" | Đọc code (Claude con) |
| 12 | ⚪ | **Phần thừa:** `GROQ_API_KEY`, `DEBUG` không dùng; API `GET /auth/me`, `GET /workspaces/{id}/boards` không ai gọi; hàm `segment_rms`, `get_workspace_for_member` không dùng; `.env.example` vẫn để `STT_PROVIDER=local` | Không ảnh hưởng người dùng; cài mới từ `.env.example` sẽ chạy Whisper | Đọc code (Claude con) |

**Không thấy vấn đề:** không còn TODO / code bỏ dở; mọi hàm gọi API ở giao diện đều có API thật; trạng thái cuộc họp và thông báo khớp giữa hai phía; quyền sửa thẻ và quyền duyệt kiểm tra ở cả máy chủ; các tình huống phòng họp (chủ phòng rời, phòng trống tự đóng, chờ ghi âm 2 phút, ghi âm đến muộn); tự nhận tên (F21); lời mời qua email.

**Hoãn có chủ đích (không tính là lỗi):** F19 xuất PDF/Word, F22 chép tin nhắn Zalo, F23–F25 email, E2–E5.

## C. Đã sửa (01/12/2026)

Phương án do người dùng chọn trước khi sửa (đều là phương án đề xuất).

### C1. Micro / camera bị trình duyệt chặn (mục A)

| Chỗ | Bây giờ |
|---|---|
| Màn hình chờ | Khung vàng *"Trình duyệt đang chặn micro của MeetFlow"* + các bước bật lại **theo thiết bị** (máy tính / Android / iPhone) + nút **Tải lại trang**. Vào phòng thì mic tự tắt (không còn hiện sai là đang bật). Lỗi khác (không có mic, mic đang bị ứng dụng khác dùng…) báo bằng tiếng Việt. |
| Trong phòng | Dải báo *"Trình duyệt đang chặn micro của bạn — mọi người không nghe được bạn"* + nút **Cách bật lại**. Nút mic / camera có dấu **"!"** vàng; bấm vào → hộp hướng dẫn (trước đây bấm không có gì xảy ra). Ô họp thu nhỏ cũng vậy. |
| Phòng đang ghi âm | Dải báo chuyển màu vàng: *"Phòng đang ghi âm nhưng trình duyệt đang chặn micro của bạn — lời bạn nói sẽ KHÔNG được ghi lại."* |
| Cho phép lại trong lúc họp | Trình duyệt báo đổi quyền → bỏ cảnh báo + thông báo *"Đã cho phép micro — bấm Bật mic khi bạn muốn nói"*. **Không tự bật mic.** |
| Hệ điều hành chặn (trình duyệt đã cho phép) | Báo riêng: *"Máy tính đang chặn trình duyệt dùng micro / camera…"* kèm chỗ bật ở Windows / macOS (không báo nhầm là "đã cho phép"). |

File: `frontend/src/lib/devicePermission.ts` (mới), `components/DeviceBlockedHelp.tsx` (mới), `stores/call.ts`, `pages/RoomPage.tsx`, `components/room/{LiveRoom,RoomControls,MiniCall,ActiveCall}.tsx`.

### C2. Cuộc họp kẹt khi worker tắt giữa chừng (mục B1)

- Trong lúc chạy mỗi việc, worker ghi "nhịp tim" lên Redis 20 giây/lần (khóa `meetflow:job-alive:<mã việc>`, hết hạn sau 60 giây). Nhịp tim có sẵn của RQ không dùng được vì với SimpleWorker nó chỉ ghi một lần, hạn tới 2 giờ.
- **Mỗi lần worker khởi động**, trước khi nhận việc mới, nó tìm các cuộc họp đang "xử lý" mà việc trên Redis đã mất / đã dừng / không còn nhịp tim:
  - đang nhận dạng → **Lỗi** + *"Xử lý bị gián đoạn… Bấm Thử lại để chạy lại từ đầu."*
  - đang tóm tắt → quay về trạng thái trước (bản ghi và biên bản cũ còn nguyên) + *"Tóm tắt bị gián đoạn… bấm Tóm tắt lại."*
  - **Không tự chạy lại** (tốn tiền dịch vụ nhận dạng đám mây; người dùng tự quyết).
- An toàn: việc còn chờ trong hàng đợi thì để yên; không kết nối được Redis thì bỏ qua lần kiểm tra (không đánh dấu oan); việc vừa được bấm (chưa kịp lên Redis) được hỏi lại sau 2 giây.

File: `backend/app/workers/recovery.py` (mới), `backend/app/workers/worker.py`.

### C3. Người bị xóa vào lại nhóm bằng link cũ (mục B2)

- Bảng `workspaces` thêm cột `blocked_user_ids` (migration `e5b7d2c40a18`, chỉ **thêm** cột, mặc định rỗng).
- Trưởng nhóm xóa ai → người đó vào danh sách chặn của nhóm (tự rời nhóm thì không bị chặn).
- Bị chặn → không vào được bằng **link mời**, **link phòng đang mở**, kể cả **phòng mở sau này**. Câu báo: *"Bạn đã bị xóa khỏi nhóm này… Hãy nhờ trưởng nhóm mời lại bằng email."*
- Trưởng nhóm **mời lại bằng email** → được vào (bấm Chấp nhận, hoặc bấm link khi lời mời còn chờ) và **tự gỡ chặn**. Từ chối lời mời thì vẫn bị chặn.
- Hộp xác nhận "Xóa … khỏi nhóm?" nói rõ hệ quả này cho trưởng nhóm.

File: `backend/app/services/block_service.py` (mới), `models/workspace.py`, `api/routes/workspaces.py`, `api/routes/notifications.py`, `services/room_service.py`, `alembic/versions/e5b7d2c40a18_…py`, `frontend/src/pages/WorkspacePage.tsx`.

### Kết quả kiểm tra

| Nội dung | Cách kiểm tra | Kết quả |
|---|---|---|
| C2 khôi phục worker | `backend/tests/test_worker_recovery.py` — 12 test (kẹt khi nhận dạng / khi tóm tắt, việc còn chờ, việc vừa bấm, người dùng vừa bấm chạy lại, Redis tắt, quy tắc hỏi Redis, nhịp tim) | ✅ đạt |
| C3 danh sách chặn | `backend/tests/test_member_block.py` — 10 test + 12 test cũ `test_security_room_revocation.py` | ✅ đạt |
| Migration | Chạy `alembic upgrade head` trên CSDL dev → có cột `blocked_user_ids` mặc định `{}` | ✅ |
| C1 micro | Trình duyệt thử đang chặn mic + camera: màn hình chờ, dải báo trong phòng, dấu "!", bấm Bật mic / Bật camera mở đúng hộp hướng dẫn, ô thu nhỏ; không lỗi console. Phòng thử kết thúc không ghi âm → không tạo cuộc họp | ✅ đã chạy thử |
| C1 — chưa thử được | Dải báo màu vàng khi phòng **đang ghi âm** (không bật ghi âm để tránh tạo cuộc họp rác); thông báo khi **cho phép lại** giữa buổi (trình duyệt thử không đổi quyền được); trường hợp **hệ điều hành chặn**; điện thoại thật | ⏳ cần thử tay |

