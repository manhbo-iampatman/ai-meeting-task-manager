# Kịch bản tự đọc để thử nhận dạng giọng nói (một người)

**Mục đích:** khi chưa hẹn được nhóm, tự đọc các đoạn ngắn dưới đây để so **Whisper (trên máy)** với **Gemini Transcribe** trên giọng người thật. Vì nội dung viết sẵn, bản ghi chuẩn chính là kịch bản → chấm được tỉ lệ lỗi (WER) ngay.

> Đây là **giọng đọc theo kịch bản**, không thay cho 10–20 cuộc họp thật của GĐ7 (người thật nói tự nhiên, chen nhau). Kết quả dùng để thử nhanh, hoặc đưa vào Chương 4 như một điều kiện riêng "đọc theo kịch bản".

## Cách thu (khoảng 15 phút)

1. **Thiết bị:** ghi âm bằng điện thoại (ứng dụng ghi âm có sẵn) hoặc nút *Ghi âm trực tiếp* của MeetFlow. Cầm máy cách miệng khoảng 30 cm.
2. **Đọc tự nhiên** như đang nói chuyện, không cần đổi giọng giữa các vai. **Không đọc** chữ trong ngoặc vuông `[Nam]`, `[Lan]`… — đó chỉ là tên vai.
3. **Đọc cả các từ đệm** có trong bài ("ờ", "à", "ừm"…). Số viết bằng chữ số thì đọc như bình thường (vd. "9 giờ 30" → "chín giờ ba mươi"; "2027" → "hai nghìn không trăm hai mươi bảy").
4. **Đọc vấp** một từ thì cứ đọc tiếp, rồi ghi lại chỗ vấp (vd. "kb1 – đọc nhầm *thứ Sáu* thành *thứ Bảy*") để mình sửa bản chuẩn. Vấp nhiều thì thu lại.
5. **Đặt tên file** theo bảng dưới rồi chép vào thư mục `experiments/data/tu_doc/` trên laptop.

| Lần thu | Kịch bản | Điều kiện | Tên file |
|---|---|---|---|
| 1 | Kịch bản 1 | Phòng yên tĩnh, tốc độ bình thường | `kb1_yen_tinh.m4a` (hoặc .mp3 / .wav) |
| 2 | Kịch bản 2 | Phòng yên tĩnh | `kb2_yen_tinh.m4a` |
| 3 | Kịch bản 3 | Phòng yên tĩnh | `kb3_yen_tinh.m4a` |
| 4 | Kịch bản 4 | Phòng yên tĩnh | `kb4_yen_tinh.m4a` |
| 5 | Kịch bản 1 | **Có tiếng ồn** (bật quạt / TV / nhạc nhỏ) | `kb1_on.m4a` |
| 6 | Kịch bản 1 | **Đọc nhanh** như đang vội | `kb1_nhanh.m4a` |

Mỗi bài đọc khoảng 45–75 giây.

---

## Kịch bản 1 — Họp nhóm giao việc (tên người, hạn chót, tự nhận việc)

> **[Nam]** Chào cả nhóm, hôm nay mình họp nhanh về tiến độ khóa luận nhé. Tuần trước bảng Kanban đã chạy ổn rồi. Lan ơi, phần khảo sát sản phẩm tương tự em làm đến đâu rồi?
>
> **[Lan]** Dạ, em đã so sánh xong Trello, Jira và Notion, còn Otter với Fireflies thì em đang viết dở.
>
> **[Nam]** Được, vậy Lan hoàn thành phần đó trước thứ Sáu tuần sau nhé.
>
> **[Lan]** Vâng ạ.
>
> **[Nam]** Còn Minh, màn hình duyệt đầu việc thế nào rồi?
>
> **[Minh]** Em xong khoảng 70% rồi anh, còn thiếu nút đẩy lên bảng.
>
> **[Nam]** Ừ, cố gắng xong trước ngày 15/12 nhé. À, phần vẽ sơ đồ cơ sở dữ liệu thì ai nhận?
>
> **[Minh]** Để em làm cho anh.
>
> **[Nam]** Cảm ơn Minh. Cuối tháng này cả nhóm gửi bản nháp chương ba cho chị Hà duyệt. Anh Tuấn béo nhớ nhắc mọi người giúp mình. Có ai hỏi gì nữa không? Không thì mình kết thúc ở đây nhé.

## Kịch bản 2 — Thuật ngữ công nghệ (tiếng Anh xen tiếng Việt)

> **[Nam]** Sáng nay mình đã deploy bản mới lên server rồi. Frontend viết bằng React và TypeScript, chạy qua Vite. Backend dùng FastAPI, dữ liệu lưu trong PostgreSQL, còn hàng đợi thì dùng Redis. Khi người dùng upload file ghi âm, worker sẽ gọi Whisper chạy trên GPU để chuyển giọng nói thành văn bản. Sau đó Gemini API tóm tắt cuộc họp và trích xuất các task. Phần realtime dùng WebSocket nên khi ai kéo thả thẻ trên bảng Kanban thì mọi người đều thấy ngay. Code được đẩy lên GitHub, mỗi tính năng làm trên một branch riêng rồi mới tạo pull request. Nhớ chạy unit test trước khi merge vào nhánh main nhé, đừng để dính bug sát deadline.

## Kịch bản 3 — Số, ngày, giờ, tiền

> **[Lan]** Mình chốt lịch như sau. Buổi họp tiếp theo vào lúc 9 giờ 30 sáng thứ Hai, ngày 7 tháng 12, tại phòng 302. Hạn nộp báo cáo là ngày 28 tháng 2 năm 2027. Kinh phí in ấn và đi lại dự kiến khoảng hai triệu rưỡi, mỗi người góp 500 nghìn. Nhóm có 5 thành viên, mỗi tuần họp 2 buổi, mỗi buổi khoảng 45 phút. Bộ dữ liệu cần từ 10 đến 20 cuộc họp, mỗi cuộc từ 3 đến 15 phút. Nếu tỉ lệ lỗi dưới 5% thì coi như đạt.

## Kịch bản 4 — Nói tự nhiên: từ đệm, tự sửa lời

> **[Minh]** Ờ thì, mình nói nhanh cái này nhé. Kiểu là hôm qua mình test thử phòng họp trên điện thoại, à không, trên máy tính bảng chứ, thì thấy tiếng hơi bị rè. Mình nghĩ là, ừm, có thể do mic hoặc do mạng yếu. Thứ Tư, à nhầm, thứ Năm tuần này mình sẽ thử lại với tai nghe. Nếu vẫn bị thì chắc phải nhờ anh Tuấn kiểm tra giúp. À mà quên, Lan nhớ nhắc mọi người điền form khảo sát trước tối Chủ nhật nha. Thế thôi, có gì nhắn mình trên Zalo nhé.

---

## Kịch bản 5 — Thử TOÀN BỘ luồng trên web: ghi âm → bản ghi → tóm tắt → đầu việc → lên bảng

**Cách làm (khoảng 10 phút):**

1. Mở MeetFlow (trên laptop: `http://localhost:5173`; trên điện thoại: link Ngrok khi đã chạy `start_web.bat`), đăng nhập, vào nhóm **"test"**.
2. Bấm **Ghi âm trực tiếp** → cho phép dùng mic → bấm nút ghi → đọc bài bên dưới (khoảng 1,5–2 phút) → bấm **Dừng & xử lý**.
3. Chờ trạng thái chuyển sang **"Đã có bản ghi"** (ElevenLabs xử lý chừng 10–20 giây). Ở thẻ Thông tin phải thấy *Nhận dạng: ElevenLabs Scribe v3 · đám mây*.
4. Bấm **✨ Tóm tắt & tạo đầu việc** → xem tóm tắt và danh sách đầu việc → đối chiếu với bảng "Kết quả mong đợi" → duyệt → **Đẩy lên bảng**.

> **[Mạnh]** Chào cả nhóm, mình bắt đầu buổi họp ngắn hôm nay nhé. Hôm nay có ba việc chính: chốt giao diện trang cuộc họp, chuẩn bị dữ liệu cho thực nghiệm, và lịch nộp báo cáo.
>
> **[Mạnh]** Đầu tiên là giao diện. Bản hiện tại mọi người thấy ổn rồi, nên mình chốt giữ nguyên bố cục, chỉ sửa lại màu nút cho dễ nhìn. Minh phụ trách sửa màu nút và kiểm tra lại trên điện thoại, xong trước thứ Sáu tuần này nhé.
>
> **[Mạnh]** Thứ hai là dữ liệu thực nghiệm. Nhóm cần ít nhất mười cuộc họp thật. Lan lên danh sách người tham gia và gửi lịch hẹn cho mọi người, hạn là thứ Hai tuần sau. Duy viết hướng dẫn gán nhãn bản ghi, khoảng cuối tuần này gửi mình xem trước. Còn phần cài Ollama và chạy thử mô hình Qwen thì để anh làm, anh sẽ xong trong tuần sau.
>
> **[Mạnh]** Thứ ba là báo cáo. Cả nhóm nộp bản nháp chương một và chương hai trước ngày 10 tháng 12. Anh Nam sẽ đọc và góp ý bản nháp trước ngày 15 tháng 12. Ngoài ra, bạn Hùng bên lớp khác nhận vẽ giúp sơ đồ use case, hạn là cuối tháng này.
>
> **[Mạnh]** Còn một vấn đề chưa chốt là có dùng dịch vụ nhận dạng giọng nói trên đám mây cho thực nghiệm hay không, cái này để buổi họp sau bàn tiếp. Có ai hỏi gì không? Không thì mình kết thúc ở đây, cảm ơn mọi người.

**Kết quả mong đợi** (tính cho ngày họp **01/12/2026, thứ Ba** — thu ngày khác thì các hạn "thứ Sáu tuần này, cuối tuần…" dời theo):

| # | Đầu việc | Người làm | Hạn chót | Thử điều gì |
|---|---|---|---|---|
| 1 | Sửa màu nút, kiểm tra trên điện thoại | **Lê Quang Minh** | 04/12/2026 (thứ Sáu tuần này) | Ghép tên "Minh" với thành viên |
| 2 | Lên danh sách người tham gia, gửi lịch hẹn | **Trần Thị Lan** | 07/12/2026 (thứ Hai tuần sau) | Ngày tương đối |
| 3 | Viết hướng dẫn gán nhãn bản ghi | **Phạm Đức Duy** | 06/12/2026 — có cờ *ước lượng* ("cuối tuần") | Hạn mơ hồ |
| 4 | Cài Ollama, chạy thử Qwen | **Để trống** — có cờ *người nói tự nhận* ("để anh làm"); bạn chọn người ở màn hình duyệt | trong tuần sau (ước lượng hoặc để trống) | Câu tự nhận việc khi không biết ai nói |
| 5 | Nộp bản nháp chương 1 và 2 | **Cả nhóm** (để trống) | 10/12/2026 | Việc của cả nhóm |
| 6 | Đọc và góp ý bản nháp | **Nguyễn Văn Nam** ("anh Nam") | 15/12/2026 | Tên có xưng hô "anh" |
| 7 | Vẽ sơ đồ use case | **"Hùng"** — không có trong nhóm → giao theo tên, hiện ở danh sách *tên chưa có người nhận* | 31/12/2026 — có cờ *ước lượng* ("cuối tháng") | Giao việc cho người chưa có tài khoản (F20/F21) |

**Tóm tắt mong đợi:** quyết định *giữ nguyên bố cục giao diện, chỉ sửa màu nút*; vấn đề còn mở *có dùng nhận dạng trên đám mây cho thực nghiệm không*.

---

## Thu xong thì làm gì

Báo mình "đã thu xong" (kèm ghi chú chỗ đọc vấp nếu có). Mình sẽ:

1. Chạy **Whisper large-v3** (trên máy) và **gemini-3.5-transcribe** (gửi file lên Google — chỉ giọng của bạn) trên từng file.
2. Chấm tỉ lệ lỗi (WER) so với kịch bản, liệt kê từng chỗ nghe sai: tên người, số / ngày, thuật ngữ tiếng Anh, từ đệm.
3. So 3 điều kiện của kịch bản 1: yên tĩnh / có ồn / đọc nhanh.

Bản ghi chuẩn của từng kịch bản (để chấm tự động) nằm ở `experiments/data/tu_doc/kbN/reference.txt` — tạo từ chính file này.
