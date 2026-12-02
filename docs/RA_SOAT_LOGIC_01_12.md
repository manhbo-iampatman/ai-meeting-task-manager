# Rà soát logic chưa hoàn thiện (01/12/2026)

Lần rà soát đầu chỉ kiểm tra và báo cáo. Cùng ngày đã **sửa mục A, B1, B2** (phần **C**); ngày 02/12 sửa tiếp **B3, B4, B5** (phần **D**) và **B6–B12** (phần **E**) — đều theo phương án người dùng chọn. **Toàn bộ 12 mục + mục A đã sửa.** Mục "Đã kiểm chứng" ghi rõ cách xác minh.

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

Mức độ: 🔴 nghiêm trọng · 🟡 trung bình · ⚪ nhỏ · ✅ đã sửa (xem phần C, D, E).

| # | Mức | Vấn đề | Người dùng gặp gì | Đã kiểm chứng |
|---|---|---|---|---|
| 1 | 🔴 ✅ | **Cuộc họp kẹt mãi** ở "Đang chờ / Đang chuyển giọng nói / AI đang tóm tắt" khi worker AI bị tắt, sập, mất điện giữa chừng — không có giới hạn thời gian, không có bước dọn việc dở khi worker khởi động lại (`backend/app/workers/worker.py`) | Thanh tiến độ đứng yên; nút Thử lại / Tóm tắt / Sửa bản ghi bị khóa (API trả 409 *"đang được xử lý"*, `routes/meetings.py:266`); lối thoát duy nhất là **xóa cuộc họp** (mất file ghi âm) | Đọc code ✅; ảnh cuộc họp #24 đứng ở 5% hôm nay khớp với lỗi này |
| 2 | 🔴 ✅ | **Người bị trưởng nhóm xóa vẫn vào lại được** nhóm và phòng họp bằng link mời cũ: `/join` không kiểm tra danh sách chặn (`routes/workspaces.py:177`); danh sách chặn chỉ có ở phòng đang mở và chỉ xét người *chưa* là thành viên (`services/room_service.py:186`) | Câu báo "không thể vào lại phòng họp này" không đúng trừ khi trưởng nhóm tự nhớ bấm "Đổi mã mời" | Đọc code ✅ |
| 3 | 🟡 ✅ | **Online Meeting: lỗi nhận dạng ghi âm của một người bị bỏ qua im lặng** — chỉ ghi log, cuộc họp vẫn "Đã có bản ghi" (`workers/online_jobs.py:247, 323, 379`) | Bản ghi thiếu hẳn lời người đó, không cảnh báo, không nút bổ sung | Đọc code (Claude con) |
| 4 | 🟡 ✅ | **"AI đang tóm tắt" hiện ngay cả khi việc còn xếp hàng** (bấm Tóm tắt là đổi thẳng sang `summarizing`, `services/meeting_service.py:364`) | Worker đang bận / chưa bật → sau 20 giây báo "Gemini đang trả lời chậm…" — sai nguyên nhân | Đọc code (Claude con) |
| 5 | ⚪ ✅ | **Nhãn "đã dùng Whisper dự phòng" của Online Meeting lấy theo người cuối cùng** (`online_jobs.py:241`) — lỗi mới từ bản sửa 01/12 | Có người phải dùng dự phòng mà trang không cảnh báo, hoặc ngược lại | Đọc code ✅ |
| 6 | ⚪ ✅ | **Gửi ghi âm phòng họp thử lại mãi** khi bị 403 (đã bị xóa khỏi nhóm) / 409 (`lib/roomTrackUploader.ts:154`) | Trình duyệt cứ 15 giây thử lại; hộp "Rời trang?" luôn bật | Đọc code (Claude con) |
| 7 | ⚪ ✅ | **Nút "Xóa bảng", "Xóa cột" hiện cho mọi thành viên** nhưng chỉ trưởng nhóm được xóa (`pages/BoardPage.tsx:114`, `routes/boards.py:101`) | Thành viên bấm → lỗi 403 | Đọc code ✅ |
| 8 | ⚪ ✅ | **Cửa sổ thẻ công việc không báo lỗi** khi xóa thẻ / gửi / xóa bình luận thất bại (`board/TaskModal.tsx:41`) | Bấm mà không thấy gì | Đọc code (Claude con) |
| 9 | ⚪ ✅ | **Không sửa được ngày họp** trên giao diện (API có, giao diện chỉ có "Đổi tên") | Chọn sai ngày lúc tải lên → mọi hạn "thứ Sáu tuần sau" tính sai | Đọc code (Claude con) |
| 10 | ⚪ ✅ | **Nhóm chưa có bảng nào** → nút "Đẩy lên bảng" bị khóa không giải thích (`meeting/ExtractedTasksView.tsx:681`) | Không biết phải tạo bảng trước | Đọc code (Claude con) |
| 11 | ⚪ ✅ | **Trang Trạng thái hệ thống không kiểm tra worker AI và LiveKit** (`routes/health.py:47`) | Worker tắt (nguyên nhân mục 1) mà trang vẫn báo "mọi thứ chạy" | Đọc code (Claude con) |
| 12 | ⚪ ✅ | **Phần thừa:** `GROQ_API_KEY`, `DEBUG` không dùng; API `GET /auth/me`, `GET /workspaces/{id}/boards` không ai gọi; hàm `segment_rms`, `get_workspace_for_member` không dùng; `.env.example` vẫn để `STT_PROVIDER=local` | Không ảnh hưởng người dùng; cài mới từ `.env.example` sẽ chạy Whisper | Đọc code (Claude con) |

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
| C1 — người dùng thử tay 02/12 | **A1** dải vàng khi phòng đang ghi âm mà mic bị chặn ✅ · **A2** cho phép lại giữa buổi (chỉ báo, không tự bật mic) ✅ · **A3** Windows chặn micro → báo đúng ✅ · **A4** điện thoại Android + Chrome: câu hướng dẫn cũ "bấm 🔒 / ⓘ" không khớp vì Chrome Android bản mới thay 🔒 bằng biểu tượng hai thanh trượt và thanh địa chỉ tự ẩn khi cuộn → đã sửa hướng dẫn (vuốt xuống cho hiện thanh địa chỉ, biểu tượng hai thanh trượt, hoặc đường vào từ menu ⋮ → Cài đặt → Cài đặt trang web → Micrô), kiểm tra bằng giả lập Android; người dùng thử lại trên điện thoại thật sau khi build lại: được | A1–A4 ✅ |

## D. Đã sửa (02/12/2026)

### D1. Online Meeting: lỗi nhận dạng của một người bị bỏ qua im lặng (mục B3)

- Bảng `meeting_tracks` thêm cột `stt_error` (migration `f3c9a1d27b55`, chỉ **thêm** cột, cho phép rỗng). Nhận dạng ghi âm của ai bị lỗi thì lưu lý do; nhận dạng lại được thì xóa.
- Trang cuộc họp hiện khung vàng *"Không nhận dạng được ghi âm của Lan — bản ghi đang thiếu lời của người này. Lý do: …"*.
- Người duyệt có nút **Thử lại phần của Lan**: chỉ nhận dạng lại người đó rồi ghép vào bản ghi, câu của người khác (kể cả chỗ đã sửa tay) giữ nguyên. Cuộc họp đã tóm tắt thì hỏi lại trước và nhắc tóm tắt lại. Trong lúc chờ hiện *"Đang nhận dạng lại ghi âm của Lan…"*; lỗi lần nữa thì khung vàng hiện lại với lý do mới. Redis tắt thì giữ nguyên lỗi cũ.
- Ghi âm đến muộn bị lỗi nhận dạng cũng được báo như vậy (trước đây chỉ ghi log).

File: `backend/app/workers/online_jobs.py`, `models/room.py`, `schemas/room.py`, `api/routes/meetings.py`, `alembic/versions/f3c9a1d27b55_…py`, `frontend/src/pages/MeetingPage.tsx`, `api/types.ts`.

### D2. Bấm Tóm tắt khi worker đang bận → báo nhầm "Gemini chậm" (mục B4)

- Không đổi backend: trạng thái `summarizing` với tiến độ **0** nghĩa là việc còn xếp hàng (worker nhận việc mới đặt tiến độ ≥ 5).
- Lúc đó trang hiện *"Đang chờ đến lượt tóm tắt…"*, nút ghi *"Đang chờ đến lượt…"*, danh sách cuộc họp ghi *"Chờ AI tóm tắt"*. Chờ quá 15 giây → nhắc *"Worker AI có thể đang bận xử lý cuộc họp khác, hoặc chưa được bật"* kèm lệnh bật.
- Câu *"Gemini đang trả lời chậm…"* chỉ hiện khi AI **đã bắt đầu** tóm tắt mà quá 20 giây.

File: `frontend/src/pages/MeetingPage.tsx`, `components/meeting/MeetingStatusBadge.tsx`.

### D3. Nhãn "Whisper dự phòng" của Online Meeting lấy theo người cuối (mục B5)

- Hàm `merge_model_labels` (`backend/app/ai/stt/fallback.py`): chỉ cần **một** người phải dùng Whisper dự phòng là cả bản ghi mang nhãn dự phòng. Ghi âm đến muộn được ghép vào cũng không làm mất cảnh báo cũ.
- Câu cảnh báo của Online Meeting đổi thành *"… ghi âm của ít nhất một người đã được nhận dạng bằng Whisper … phần đó có thể kém chính xác hơn"*.

### Kết quả kiểm tra (02/12)

| Nội dung | Cách kiểm tra | Kết quả |
|---|---|---|
| D1 + D3 | `backend/tests/test_online_track_errors.py` — 10 test (một người lỗi → có cảnh báo; thử lại thành công / lỗi lần nữa / Redis tắt; chỉ người duyệt được bấm; thử lại cả cuộc họp xóa lỗi cũ; nhãn dự phòng khi người đầu / người cuối dùng dự phòng; ghi âm đến muộn giữ cảnh báo) | ✅ đạt |
| Migration | `alembic upgrade head` trên CSDL dev → cột `stt_error` cho phép rỗng | ✅ |
| Toàn bộ backend | `pytest` | ✅ 428/428 đạt |
| D2 trên trình duyệt | Tạm đặt cuộc họp thử #22 về "đang chờ tóm tắt" (tiến độ 0): thấy "Chờ AI tóm tắt", "Đang chờ đến lượt tóm tắt…", sau 17 giây hiện lời nhắc worker, không có "Gemini chậm"; đặt tiến độ 5 → đổi sang "AI đang đọc bản ghi…". Đã trả cuộc họp về nguyên trạng | ✅ đã chạy thử |
| D1 trên trình duyệt | Tạm đặt lỗi cho ghi âm của Lan trong cuộc họp #14: khung vàng + lý do hiện đúng; tài khoản Lan (không phải người duyệt) không thấy nút Thử lại — đúng phân quyền. Đã trả về nguyên trạng | ✅ đã chạy thử |
| Nút **Thử lại phần của …** | Đã thử trên giao diện ngày 02/12 — xem phần E | ✅ |
| Chưa thử được | Một cuộc họp Online Meeting **thật** (người thật, ElevenLabs thật) có người bị lỗi nhận dạng | ⏳ cần thử tay |

## E. Đã sửa (02/12/2026) — các điểm nhỏ B6–B12

Người dùng chọn (02/12): B6 xóa ghi âm + báo một lần; B9 tự tính lại hạn chót; B12 xóa phần thừa nhưng giữ 2 API; `.env.example` để `elevenlabs`.

| # | Bây giờ | File |
|---|---|---|
| B6 | Bị xóa khỏi nhóm (403) → dừng gửi, xóa ghi âm tạm trong trình duyệt, báo **một lần** bằng thẻ nhỏ ở góc: *"Bạn không còn ở trong nhóm nên phần ghi âm phòng họp còn lại không gửi được nữa…"*. Ghi âm đã chốt (409), phòng đã đóng (410), khúc không hợp lệ (400) → dừng, không thử lại mãi. Hộp "Rời trang?" không còn bật mãi | `frontend/src/lib/roomTrackUploader.ts`, `components/call/UploadDroppedNotice.tsx` (mới), `components/Layout.tsx` |
| B7 | Nút **Xóa bảng** và **Xóa cột** chỉ hiện cho trưởng nhóm (khớp quyền ở backend) | `pages/BoardPage.tsx`, `components/board/KanbanBoard.tsx`, `KanbanColumn.tsx` |
| B8 | Cửa sổ thẻ công việc báo lỗi khi xóa thẻ, gửi / xóa bình luận thất bại | `components/board/TaskModal.tsx` |
| B9 | Nút **Đổi ngày họp** (người duyệt). Đổi ngày → tự tính lại hạn chót của đầu việc **chưa đẩy** từ câu gốc ("thứ Sáu tuần này"); hạn người duyệt đã chọn tay và việc đã lên bảng **giữ nguyên**; báo *"Đã tính lại hạn chót cho N đầu việc… M việc đã lên bảng giữ nguyên hạn cũ"*. Đang xử lý thì không cho đổi ngày (409) | `backend/app/services/meeting_service.py` (`reschedule_draft_dues`), `api/routes/meetings.py`, `frontend/src/pages/MeetingPage.tsx` |
| B10 | Nhóm chưa có bảng → dòng nhắc *"Nhóm chưa có bảng công việc nào nên chưa đẩy được. Tạo bảng ở trang nhóm…"* | `components/meeting/ExtractedTasksView.tsx` |
| B11 | Trang **/status** thêm 2 dòng: **Worker AI** (chưa chạy / đang rảnh / đang xử lý N việc / có vẻ đã tắt giữa chừng — dựa vào "nhịp tim") và **LiveKit** (còn trả lời không, bao nhiêu phòng đang mở) | `backend/app/api/routes/health.py`, `core/queue.py`, `core/livekit.py`, `frontend/src/pages/StatusPage.tsx` |
| B12 | Xóa cấu hình `DEBUG`, `GROQ_API_KEY` và hàm `segment_rms`, `get_workspace_for_member` (không ai dùng). **Giữ** 2 API `GET /auth/me`, `GET /workspaces/{id}/boards`. `.env.example` để `STT_PROVIDER=elevenlabs` kèm ghi chú (chưa có khóa → tự dùng Whisper dự phòng) | `backend/app/core/config.py`, `.env.example`, `ai/audio_mix.py`, `api/deps.py` |

### Kết quả kiểm tra (02/12, đợt E)

| Nội dung | Cách kiểm tra | Kết quả |
|---|---|---|
| B9, B11 | `backend/tests/test_review_small_fixes.py` — 9 test (tính lại hạn chỉ cho việc chưa đẩy & hạn tự tính; đổi tên không đụng hạn; đang xử lý → 409; thành viên thường → 403; worker chưa chạy / rảnh / bận / chết giữa chừng; LiveKit lên / xuống) | ✅ đạt |
| Nút "Thử lại phần của …" (từ đợt D) | **Thử trên giao diện thật** trong một nhóm thử riêng (tài khoản test Lan làm trưởng nhóm, Minh bị "lỗi nhận dạng" giả, không gọi ElevenLabs): thấy khung vàng + nút → bấm → "Đang nhận dạng lại…" → việc được đưa vào hàng đợi Redis thật → xử lý xong thì khung tự biến mất, lời của Minh tự hiện trong bản ghi. Đã xóa nhóm thử, không để lại việc trong hàng đợi | ✅ đã chạy thử |
| B9 trên giao diện | Trong nhóm thử: Đổi ngày họp 02/12 → 30/11 → tiêu đề đổi ngày + dòng thông báo | ✅ đã chạy thử |
| B11 trên giao diện | Trang /status: Worker AI "Lỗi — chưa chạy, chạy python -m app.workers.worker"; LiveKit "Hoạt động · 0 phòng" | ✅ đã chạy thử |
| B7 trên giao diện | Lan (thành viên thường ở nhóm "test") không thấy "Xóa bảng"; Lan là trưởng nhóm thử thì thấy | ✅ đã chạy thử |
| Toàn bộ backend | `pytest` (sau khi chạy /simplify làm gọn code) | ✅ 438/438 đạt |
| Người dùng thử tay 02/12 | **B8**: tắt backend rồi gửi bình luận → chữ đỏ ngay dưới ô bình luận ✅ (lúc thử câu báo còn chung chung "Đã có lỗi xảy ra" vì Vite / Ngrok trả lỗi 5xx thay cho backend đã tắt → đã sửa `errorMessage`: lỗi 5xx không kèm lý do giờ báo "Máy chủ chưa phản hồi được (đang tắt hoặc gặp lỗi) — thử lại sau ít phút"; lỗi có lý do cụ thể vẫn giữ nguyên); bật lại backend thì gửi được ✅. **C3**: Lan bị xóa khỏi nhóm thử → mở lại link phòng: "…không vào được phòng họp. Hãy nhờ trưởng nhóm mời lại bằng email" ✅; mở lại link mời: "…không vào lại được bằng link mời…" ✅; trưởng nhóm mời lại bằng email → Lan nhận lời mời Chấp nhận / Từ chối ✅ | ✅ |
| Còn chờ xác nhận | B6: thẻ báo "phần ghi âm còn lại không gửi được" ở máy Lan ngay lúc bị xóa khi đang ghi âm, và không còn hộp "Rời trang?"; bấm Chấp nhận lời mời rồi vào lại nhóm / phòng được | ⏳ |
| B10 — người dùng thử tay 02/12 | Nhóm "Thử" xóa bảng, cuộc họp dán văn bản → Tóm tắt ra 5 đầu việc → hiện dòng nhắc "Nhóm chưa có bảng công việc nào nên chưa đẩy được. Tạo bảng ở trang nhóm…", nút "Đẩy 5 việc lên bảng" bị khóa | ✅ |

