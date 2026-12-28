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
| B6 — chạy thử tự động 24/12 | **Mức xác minh: đã chạy thử trên giao diện thật bằng 3 Chrome ẩn dùng mic giả (file .wav), tài khoản test, nhóm thử riêng "Thử B6 (23/12)" — chưa phải người thật thử tay.** Lan đang ghi âm (đã gửi 10 khúc) thì trưởng nhóm bấm **Xóa** trên trang nhóm → khúc kế tiếp bị máy chủ từ chối đúng 1 lần (403) → thẻ *"Bạn không còn ở trong nhóm nên phần ghi âm phòng họp còn lại không gửi được nữa và đã được xóa khỏi trình duyệt."* hiện sau 0,9 giây, chỉ 1 thẻ; 25 giây sau không gửi lại lần nào; ghi âm tạm trong trình duyệt trống; tải lại trang thật không bật hộp "Rời trang?"; trưởng nhóm vẫn ở trong phòng, phòng vẫn ghi âm. Lan mở lại link phòng, bấm "Vào phòng" → bị từ chối (403) kèm câu "…không vào được phòng họp. Hãy nhờ trưởng nhóm mời lại bằng email"; link mời cũ cũng bị từ chối. Trưởng nhóm mời lại bằng email → Lan bấm **Chấp nhận** → vào lại nhóm → "Tham gia phòng" → vào lại phòng, ghi âm gửi tiếp. Kết thúc phòng → bản ghi ElevenLabs 13 câu có tên người nói (đều của trưởng nhóm: file giọng giả của Lan chỉ bắt đầu có tiếng ở giây 53, đúng lúc bị xóa) | ✅ đã chạy thử |
| Phát hiện thêm khi thử 24/12 — **đã sửa 28/12** | **(1)** Đang họp bấm **F5** → hộp "Rời trang?" → chọn **ở lại** nhưng vẫn bị rời phòng và bị đưa về trang nhóm, không có lời giải thích. Nguyên nhân: thư viện LiveKit mặc định `disconnectOnPageLeave: true`, tự ngắt ngay khi có sự kiện rời trang; `components/room/ActiveCall.tsx` coi đó là người dùng tự rời. Đã tái hiện bằng phím F5 thật trên Chrome ẩn (phòng không ghi âm). **(2)** Người vừa bị xóa khỏi nhóm bị đưa về màn hình chờ, ở đó ghi *"Bạn bị mất kết nối với phòng họp… bấm Vào phòng để vào lại"* và *"Bấm Vào phòng là bạn được thêm vào nhóm"* — cả hai câu đều không đúng với người đã bị chặn. Câu từ chối đúng chỉ hiện sau khi bấm, và nằm dưới nút nên màn hình thấp phải cuộn mới thấy (`pages/RoomPage.tsx`) | ✅ xem phần F |
| B10 — người dùng thử tay 02/12 | Nhóm "Thử" xóa bảng, cuộc họp dán văn bản → Tóm tắt ra 5 đầu việc → hiện dòng nhắc "Nhóm chưa có bảng công việc nào nên chưa đẩy được. Tạo bảng ở trang nhóm…", nút "Đẩy 5 việc lên bảng" bị khóa | ✅ |

## F. Đã sửa (28/12/2026) — hai phát hiện khi thử B6

Người dùng chọn (28/12): người đã bị xóa mở link phòng thì **chỉ hiện câu báo**, không hiện màn hình chờ, câu dừng ở "…không vào được phòng họp."; người đang họp bị đưa ra thì ghi *"Bạn đã bị đưa ra khỏi phòng họp vì không còn ở trong nhóm này."*

| Mục | Hành vi mới | File chính |
|---|---|---|
| F5 giữa buổi họp (A6 trong HANDOFF) | Tắt `disconnectOnPageLeave` của LiveKit (nó rời phòng ngay ở `beforeunload`, trước cả khi người dùng trả lời hộp "Rời trang?"). Thay bằng `LeaveOnPageHide`: chỉ rời phòng ở `pagehide`, tức là khi trang **thật sự** bị đóng. Chọn ở lại → vẫn ở trong phòng; chọn rời → người khác thấy mình rời ngay | `frontend/src/components/room/ActiveCall.tsx` |
| Màn hình của người bị xóa (A7 trong HANDOFF) | Máy chủ trả thêm cờ `blocked` trong thông tin phòng (cùng điều kiện với lúc bấm "Vào phòng": đã bị trưởng nhóm xóa, chưa được mời lại). Giao diện thấy cờ này thì hiện thẳng *"Bạn đã bị xóa khỏi nhóm này nên không vào được phòng họp."* + link về trang chủ; không còn màn hình chờ, không hỏi quyền micro. Thêm lý do kết thúc cuộc họp `removed` (LiveKit báo `PARTICIPANT_REMOVED`) thay cho "mất kết nối": trang phòng và thẻ ở góc đều ghi câu người dùng chọn, thẻ không còn nút "Vào lại phòng". Được mời lại bằng email thì màn hình chờ hiện lại | `backend/app/api/routes/rooms.py`, `schemas/room.py`, `services/block_service.py` (`is_refused`); `frontend/src/pages/RoomPage.tsx`, `components/call/CallEndedNotice.tsx`, `CallHost.tsx`, `stores/call.ts` |

Không đổi CSDL (không có migration). Câu máy chủ trả về khi bị từ chối (403) **giữ nguyên** bản dài "…Hãy nhờ trưởng nhóm mời lại bằng email"; giờ chỉ còn gặp nó khi bị xóa đúng lúc đang đứng ở màn hình chờ.

### Kết quả kiểm tra (28/12, đợt F)

| Nội dung | Cách kiểm tra | Kết quả |
|---|---|---|
| Cờ `blocked` | 4 test mới trong `backend/tests/test_member_block.py`: bị xóa → `blocked`; phòng mở sau khi xóa cũng vậy; cờ khớp với việc bấm "Vào phòng" (kể cả sau khi được mời lại); tự rời nhóm / người lạ có link → không bị chặn | ✅ đạt |
| Toàn bộ backend | `pytest` | ✅ 454/454 đạt |
| Giao diện | `tsc -b` đạt; `oxlint` không có cảnh báo ở các file đã sửa | ✅ |
| F5 giữa buổi họp | **Chạy thử trên giao diện thật** (2 Chrome ẩn, mic giả, phím F5 thật, không ghi âm): chọn ở lại → vẫn ở trong phòng, người kia vẫn thấy mình; chọn rời → người kia thấy mình rời sau 1,8 giây; tải lại xong ở màn hình chờ và vào lại được | ✅ đã chạy thử |
| Người bị xóa | **Chạy thử trên giao diện thật**: bị xóa lúc đang họp → câu "bị đưa ra khỏi phòng họp…" hiện sau 0,3 giây, không còn màn hình chờ; mở lại link phòng → chỉ có câu báo + link về trang chủ, không gọi máy chủ xin vào; mời lại bằng email → màn hình chờ hiện lại, vào được. Bị xóa lúc cuộc họp đang thu nhỏ → thẻ ở góc ghi đúng câu, không có nút "Vào lại phòng"; mời lại → Chấp nhận → "Tham gia phòng" (không tải lại trang) → thấy màn hình chờ, không kẹt ở câu cũ | ✅ đã chạy thử (18/18 bước) |
| Chưa kiểm tra | Người thật thử tay; điện thoại (Safari / Chrome di động) với thao tác đóng tab; trường hợp đang **ghi âm** rồi bấm F5 chọn ở lại | ⏳ |

Thấy thêm trong lúc thử: người bị xóa lúc đang mở trang nhóm thì trang đó vẫn hiện nội dung cũ (còn tên họ trong danh sách thành viên, còn nút "Tham gia phòng") cho tới khi họ chuyển trang → **đã sửa cùng ngày, xem phần G**.

## G. Đã sửa (28/12/2026, đợt hai) — A3, A4, A5 trong HANDOFF và trang của người bị xóa

Người dùng chọn (28/12): câu báo khi LiveKit Cloud lỗi là câu ngắn, phần kỹ thuật chỉ ghi ở trang Trạng thái hệ thống; người bị xóa lúc đang mở trang thì trang đổi sang câu *"Bạn không còn ở trong nhóm này."* + link về trang chủ; sửa cả ba trang (nhóm, bảng công việc, cuộc họp).

| Mục | Hành vi mới | File chính |
|---|---|---|
| A3 — email tổng kết 18:00 có thể mất cả ngày | `run_if_due` đặt khóa Redis trước khi gửi (để nhiều tiến trình không gửi trùng). Nếu việc đọc CSDL ném lỗi thì giờ **nhả khóa** rồi mới ném lỗi tiếp → phút sau `digest_watcher` thử lại. Nhả khóa mà Redis cũng lỗi thì vẫn giữ nguyên lỗi gốc | `backend/app/services/digest_service.py` |
| A4 — tiêu đề có dấu xuống dòng làm hỏng lượt gửi | `send_email` gộp mọi khoảng trắng trong tiêu đề thành một dấu cách, và đưa cả phần tạo email vào khối `try`: một email hỏng chỉ bị bỏ qua (ghi log), các email sau trong cùng lượt vẫn được gửi | `backend/app/services/email_service.py` |
| A5 — câu báo sai khi LiveKit Cloud lỗi | Thêm `lk.is_remote()` (LiveKit không chạy trên máy này). Không tạo được phòng: đang dùng LiveKit Cloud → *"Không kết nối được máy chủ phòng họp. Hãy thử lại sau ít phút."*; đang dùng Docker trên máy → câu cũ "mở Docker Desktop…". Trang Trạng thái hệ thống: gợi ý kiểm tra mạng và khóa LiveKit thay cho gợi ý chạy Docker | `backend/app/core/livekit.py`, `services/room_service.py`, `api/routes/health.py` |
| Người bị xóa vẫn thấy nội dung cũ | Khi xóa thành viên, máy chủ vốn đã đóng kết nối realtime của người đó (mã 1008) nhưng giao diện không làm gì. Giờ `useRealtime` ghi kênh bị cắt vào `stores/access.ts` và gọi `onRevoked`; hai hook `useWorkspaceSocket`, `useBoardSocket` bỏ dữ liệu đang giữ và hỏi lại máy chủ. Máy chủ trả 404 **và** kênh vừa bị cắt → trang hiện câu báo (`PageNotice`). Cần cả hai điều kiện để không báo nhầm khi kết nối chỉ bị chậm, hoặc khi bảng / cuộc họp bị xóa. Ba trang này cũng không còn thử lại 3 lần khi gặp 404 (trước đây chờ khoảng 7 giây mới báo "Không tìm thấy…"). Chấp nhận lời mời trong chuông thông báo giờ tải lại trang nhóm đang mở | `frontend/src/hooks/useRealtime.ts`, `useWorkspaceSocket.ts`, `useBoardSocket.ts`, `stores/access.ts` (mới), `components/ui.tsx`, `pages/WorkspacePage.tsx`, `BoardPage.tsx`, `MeetingPage.tsx`, `components/NotificationBell.tsx`, `lib/utils.ts` |

Không đổi CSDL, không đổi API.

### Kết quả kiểm tra (28/12, đợt G)

| Nội dung | Cách kiểm tra | Kết quả |
|---|---|---|
| A3 | 2 test mới: lần đầu lỗi → khóa được nhả, phút sau gửi được, gửi xong không gửi lại; Redis lỗi lúc nhả khóa → vẫn báo lỗi gốc | ✅ đạt |
| A4 | 2 test mới với máy chủ email giả: tiêu đề có dấu xuống dòng vẫn gửi được (tiêu đề đã gộp thành một dòng); một email hỏng không chặn email sau | ✅ đạt |
| A5 | Test `test_livekit_down_is_reported_clearly` và `test_livekit_check` kiểm cả hai trường hợp (Docker trên máy / LiveKit Cloud), đặt rõ `LIVEKIT_URL` để không phụ thuộc `backend/.env` của từng máy. Gọi thử hàm kiểm tra với một địa chỉ LiveKit Cloud không tồn tại → ra đúng gợi ý mới | ✅ đạt |
| Toàn bộ backend | `pytest` | ✅ 458/458 đạt (454 + 4 test mới) |
| Giao diện | `tsc -b` đạt; `oxlint` không có cảnh báo ở các file đã sửa | ✅ |
| Người bị xóa — 3 trang | **Chạy thử trên giao diện thật** (1 Chrome ẩn, trưởng nhóm thao tác qua API, nhóm thử "Thử B6 (23/12)"): trang nhóm, trang bảng, trang cuộc họp đều tự đổi sang câu báo (0,1–2,2 giây), không còn nội dung cũ, địa chỉ trang giữ nguyên. Được mời lại → bấm Chấp nhận trong chuông → trang nhóm hiện lại mà không tải lại trang, nối lại realtime; xóa lần hai câu báo hiện lại. Về trang chủ: nhóm không còn trong danh sách. Thành viên bình thường xem 12 giây không bị báo nhầm. Không có lỗi JavaScript | ✅ đã chạy thử (18/18 bước) |
| Chưa kiểm tra | A3, A4 với Gmail thật (chưa cấu hình SMTP); A5 trên giao diện khi LiveKit Cloud hỏng thật; người thật thử tay; điện thoại | ⏳ |

Còn tồn tại, **chưa sửa** (thấy khi đọc code, chưa chạy thử):
- Người bị xóa lúc đang đứng ở **trang chủ** vẫn thấy thẻ nhóm cho tới khi trang tự tải lại (quay lại tab); bấm vào thì gặp "Không tìm thấy nhóm".
- Trưởng nhóm **xóa cả nhóm** khi thành viên đang xem: máy chủ không báo gì cho các trang đang mở (`delete_workspace` không phát sự kiện), nên họ vẫn thấy nội dung cũ.
- Nếu việc tạo email tổng kết của **một** nhóm luôn lỗi (dữ liệu hỏng) thì cả lượt bị thử lại mỗi phút và không nhóm nào nhận được; chưa tách lỗi theo từng nhóm.

