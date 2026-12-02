"""Khởi động worker xử lý hàng đợi `meetings`.

Chạy (trong thư mục backend, đã kích hoạt .venv):
    python -m app.workers.worker

Vì sao không dùng lệnh `rq worker` mặc định?
- Worker mặc định của RQ dùng os.fork() — Windows KHÔNG có fork.
- SimpleWorker chạy job ngay trong tiến trình hiện tại → dùng được trên
  Windows, và còn có lợi: mô hình Whisper nạp 1 lần, giữ trong VRAM cho
  các job sau (không phải nạp lại mỗi lần, tiết kiệm ~10 giây/job).
- Timeout dùng TimerDeathPenalty (luồng hẹn giờ) thay cho tín hiệu SIGALRM
  vốn không có trên Windows.
- Worker xử lý TUẦN TỰ từng cuộc họp → GPU 4GB không bao giờ bị tràn bộ nhớ.

Worker bị tắt giữa chừng thì sao? Lần khởi động sau, trước khi nhận việc mới, worker tìm các cuộc họp
còn kẹt "đang xử lý" mà không còn ai làm và chuyển sang "bị gián đoạn — bấm Thử lại" (xem `recovery.py`).
"""

import logging
import sys

from rq import SimpleWorker
from rq.timeouts import TimerDeathPenalty

from app.core.queue import meeting_queue, redis_conn
from app.workers.recovery import JobHeartbeat


class WindowsSimpleWorker(SimpleWorker):
    death_penalty_class = TimerDeathPenalty

    def execute_job(self, job, queue):
        # Ghi "nhịp tim" suốt lúc chạy việc → worker chết thì lần sau biết việc này đã bị gián đoạn
        with JobHeartbeat(self.connection, job.id):
            return super().execute_job(job, queue)


def _configure_stdio_utf8() -> None:
    """Đặt UTF-8 cho cả stdout và stderr để console Windows in được tiếng Việt (kể cả logging)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")


def main() -> None:
    _configure_stdio_utf8()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("worker")

    # Gỡ các cuộc họp bị kẹt "đang xử lý" do lần chạy trước của worker bị tắt giữa chừng
    try:
        from app.core.database import SessionLocal
        from app.workers.recovery import job_still_alive, recover_interrupted_meetings

        with SessionLocal() as db:
            fixed = recover_interrupted_meetings(db, lambda job_id: job_still_alive(redis_conn, job_id))
        if fixed:
            log.warning("Đã chuyển %d cuộc họp bị gián đoạn sang 'bấm Thử lại': %s", len(fixed), fixed)
    except Exception:  # noqa: BLE001 — Redis / CSDL chưa sẵn sàng: bỏ qua lần kiểm tra này, KHÔNG đánh dấu bừa
        log.exception("Không kiểm tra được các cuộc họp bị gián đoạn")

    # Nạp sẵn mô hình ngay khi khởi động → job đầu tiên không phải chờ, và lỗi GPU lộ ra sớm
    try:
        from app.ai.stt import get_stt_provider

        log.info("Đang nạp mô hình nhận dạng giọng nói...")
        stt = get_stt_provider()
        log.info("Sẵn sàng: %s", stt.name)
    except Exception:  # noqa: BLE001
        log.exception("Không nạp được mô hình STT — job sẽ thử nạp lại khi chạy")

    worker = WindowsSimpleWorker([meeting_queue], connection=redis_conn)
    worker.work(with_scheduler=False)


if __name__ == "__main__":
    main()
