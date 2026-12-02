"""Khôi phục cuộc họp bị KẸT ở trạng thái "đang xử lý" khi worker tắt giữa chừng.

Tình huống: worker đang nhận dạng / tóm tắt thì bị tắt (đóng cửa sổ, Ctrl+C, máy sập, hết RAM…).
Cuộc họp vẫn ghi `queued` / `transcribing` / `summarizing` mãi mãi: trang web quay vòng không dừng,
còn nút "Thử lại" / "Tóm tắt lại" bị API từ chối (409 "đang được xử lý") → người dùng bị kẹt.

Cách xử lý — chạy MỖI LẦN worker khởi động, TRƯỚC khi nhận việc mới:
- Mỗi cuộc họp đang xử lý đều có `job_id` (mã việc trên Redis). Hỏi Redis việc đó còn "sống" không:
    • còn chờ trong hàng đợi → để yên, worker sẽ làm tiếp;
    • đang chạy và còn "nhịp tim" (khóa `meetflow:job-alive:<job_id>` do `JobHeartbeat` ghi 20 giây/lần,
      hết hạn sau 60 giây) → có worker khác đang làm, để yên;
    • còn lại (mất khỏi Redis, đã dừng / lỗi, "đang chạy" mà không còn nhịp tim) → BỊ GIÁN ĐOẠN.
- Gián đoạn lúc nhận dạng → `failed` + lời nhắn "bấm Thử lại". KHÔNG tự chạy lại: dịch vụ nhận dạng trên
  đám mây tính tiền theo phút, và có thể chính file này làm worker sập — để người dùng tự quyết.
- Gián đoạn lúc tóm tắt → quay về trạng thái trước đó (bản ghi còn nguyên, biên bản cũ nếu có)
  + lời nhắn "bấm Tóm tắt lại".
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from rq import Queue
from rq.exceptions import NoSuchJobError
from rq.job import Job, JobStatus
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Meeting, MeetingStatus
from app.services.meeting_service import notify_meeting
from app.workers.jobs import status_after_ai

log = logging.getLogger(__name__)

ALIVE_KEY_PREFIX = "meetflow:job-alive:"
ALIVE_TTL_SEC = 60
ALIVE_EVERY_SEC = 20

INTERRUPTED_TRANSCRIBE = (
    "Xử lý bị gián đoạn vì bộ xử lý nền (worker) đã tắt giữa chừng. Bấm Thử lại để chạy lại từ đầu."
)
INTERRUPTED_SUMMARY = (
    "Tóm tắt bị gián đoạn vì bộ xử lý nền (worker) đã tắt giữa chừng. Bản ghi vẫn còn nguyên — bấm Tóm tắt lại."
)

# Việc chưa chạy, vẫn đang đợi đến lượt
_WAITING = {JobStatus.CREATED, JobStatus.QUEUED, JobStatus.DEFERRED, JobStatus.SCHEDULED}


def alive_key(job_id: str) -> str:
    return f"{ALIVE_KEY_PREFIX}{job_id}"


class JobHeartbeat:
    """Trong lúc worker chạy một việc: cứ `every` giây ghi lại khóa "còn sống" (hết hạn sau `ttl` giây).

    Worker chết thì không ai ghi nữa → khóa tự hết hạn → lần khởi động sau biết việc đó đã bị gián đoạn.
    (Nhịp tim có sẵn của RQ không dùng được: với SimpleWorker nó chỉ ghi MỘT lần lúc bắt đầu việc,
    hạn = thời gian tối đa của việc + 60 giây → worker chết rồi vẫn trông như đang chạy tới 2 giờ.)
    """

    def __init__(self, connection: Any, job_id: str, *, every: float = ALIVE_EVERY_SEC, ttl: int = ALIVE_TTL_SEC):
        self.connection = connection
        self.key = alive_key(job_id)
        self.every = every
        self.ttl = ttl
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _beat(self) -> None:
        while True:
            try:
                self.connection.set(self.key, "1", ex=self.ttl)
            except Exception:  # noqa: BLE001 — Redis chớp tắt: lần sau ghi lại, không làm hỏng việc đang chạy
                log.debug("Không ghi được nhịp tim %s", self.key)
            if self._stop.wait(self.every):
                return

    def __enter__(self) -> JobHeartbeat:
        self._thread = threading.Thread(target=self._beat, name="meetflow-job-heartbeat", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        try:
            self.connection.delete(self.key)
        except Exception:  # noqa: BLE001
            pass


def job_still_alive(connection: Any, job_id: str | None) -> bool:
    """Việc `job_id` trên Redis còn sống (đang chờ đến lượt, hoặc đang chạy và còn nhịp tim) không?

    Không kết nối được Redis → để lỗi bay ra cho nơi gọi bỏ qua lần kiểm tra này
    (KHÔNG được coi là "đã chết" rồi đánh dấu oan cả loạt cuộc họp).
    """
    if not job_id:
        return False
    try:
        job = Job.fetch(job_id, connection=connection)
    except NoSuchJobError:
        return False
    status = job.get_status(refresh=True)
    if status == JobStatus.QUEUED:
        # Hàng đợi có thể đã bị xóa (vd. `rq empty`) trong khi việc vẫn ghi "queued"
        return Queue(job.origin, connection=connection).get_job_position(job_id) is not None
    if status in _WAITING:
        return True
    if status == JobStatus.STARTED:
        return bool(connection.exists(alive_key(job_id)))
    return False  # finished / failed / stopped / canceled mà cuộc họp vẫn "đang xử lý" → kẹt


def mark_interrupted(m: Meeting) -> None:
    """Đưa cuộc họp đang kẹt về trạng thái người dùng xử lý tiếp được."""
    if m.status == MeetingStatus.SUMMARIZING:
        # Tóm tắt dở: bản ghi không mất; còn biên bản cũ thì vẫn ở bước duyệt / hoàn tất
        m.status = status_after_ai(m)
        m.progress = 100
        m.error = INTERRUPTED_SUMMARY
    else:
        m.status = MeetingStatus.FAILED
        m.progress = 0
        m.error = INTERRUPTED_TRANSCRIBE
    m.status_note = None
    m.job_id = None


def recover_interrupted_meetings(
    db: Session,
    is_alive: Callable[[str | None], bool],
    *,
    grace_sec: float = 2.0,
) -> list[int]:
    """Tìm và gỡ các cuộc họp kẹt. Trả về danh sách id đã gỡ.

    `grace_sec`: API ghi `job_id` xuống CSDL TRƯỚC rồi mới đẩy việc lên Redis (vài mili giây sau). Việc nào
    lần đầu hỏi chưa thấy thì đợi một chút hỏi lại, tránh đánh dấu oan cuộc họp vừa được bấm xử lý.
    """
    rows = db.execute(
        select(Meeting.id, Meeting.job_id)
        .where(Meeting.status.in_(sorted(MeetingStatus.PROCESSING)))
        .order_by(Meeting.id)
    ).all()
    db.rollback()  # không giữ giao dịch mở trong lúc hỏi Redis / chờ
    suspects = [(mid, job_id) for mid, job_id in rows if not is_alive(job_id)]
    if suspects and grace_sec > 0:
        time.sleep(grace_sec)
        suspects = [(mid, job_id) for mid, job_id in suspects if not is_alive(job_id)]

    fixed: list[int] = []
    for mid, job_id in suspects:
        m = db.scalar(
            select(Meeting).where(Meeting.id == mid).with_for_update(of=Meeting).execution_options(populate_existing=True)
        )
        # Trong lúc kiểm tra, người dùng có thể đã xóa / bấm chạy lại (job mới) → không đụng vào
        if m is None or m.status not in MeetingStatus.PROCESSING or m.job_id != job_id:
            db.rollback()
            continue
        before = m.status
        mark_interrupted(m)
        db.commit()
        notify_meeting(m)
        log.warning("Cuộc họp #%s bị gián đoạn khi đang %s → %s", mid, before, m.status)
        fixed.append(mid)
    return fixed
