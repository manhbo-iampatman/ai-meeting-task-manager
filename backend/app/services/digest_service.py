"""F25 — Email tổng kết cuối ngày cho trưởng nhóm (quyết định 16/11/2026; giờ gửi 18:00 chốt 02/12/2026).

Mỗi nhóm một email gửi trưởng nhóm: việc xong hôm nay, việc đang làm, việc quá hạn và AI đang trễ.
- Ngày nào nhóm không có gì để báo (không ai xong việc, không có việc mới, không có việc quá hạn) → không gửi.
- Trưởng nhóm tắt "Nhận email thông báo" → không gửi.
- Backend tự kiểm tra mỗi phút (xem `app/main.py`); từ `DAILY_DIGEST_HOUR` trở đi thì gửi, MỖI NGÀY MỘT LẦN
  (khóa trên Redis → bật backend muộn hơn 18:00 vẫn gửi bù, nhiều tiến trình cũng không gửi trùng;
  đọc CSDL lỗi thì nhả khóa để phút sau thử lại).
"""

from __future__ import annotations

import contextlib
import logging
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models import Board, BoardColumn, Task, User, Workspace, WorkspaceMember
from app.services.email_service import Email, app_link, render, send_all, wants_email

log = logging.getLogger(__name__)

DIGEST_LOCK = "meetflow:digest:{}"
MAX_LISTED = 8  # mỗi mục chỉ liệt kê tối đa 8 việc cho email gọn


def _who(t: Task) -> str:
    return (t.assignee.full_name if t.assignee else None) or t.assignee_name or "chưa có người làm"


def _local_day(day: date) -> tuple[datetime, datetime]:
    """Đầu và cuối ngày `day` theo giờ máy chủ (giờ Việt Nam), dạng có múi giờ để so với cột timestamptz."""
    start = datetime.combine(day, time.min).astimezone()
    return start, start + timedelta(days=1)


def build_digest(db: Session, ws: Workspace, today: date) -> Email | None:
    """Tạo email tổng kết của một nhóm, hoặc None nếu không cần gửi."""
    owner = db.get(User, ws.owner_id)
    if not wants_email(owner) or db.get(WorkspaceMember, (ws.id, ws.owner_id)) is None:
        return None
    rows = db.execute(
        select(Task, BoardColumn.is_done)
        .join(BoardColumn, Task.column_id == BoardColumn.id)
        .join(Board, Task.board_id == Board.id)
        .where(Board.workspace_id == ws.id)
        .order_by(Task.due_date.is_(None), Task.due_date, Task.id)
    ).all()
    start, end = _local_day(today)
    done_today = [t for t, is_done in rows if is_done and t.completed_at and start <= t.completed_at < end]
    open_tasks = [t for t, is_done in rows if not is_done]
    overdue = [t for t in open_tasks if t.due_date and t.due_date < today]
    new_today = [t for t, _ in rows if t.created_at and start <= t.created_at < end]
    if not done_today and not overdue and not new_today:
        return None  # hôm nay nhóm không có gì để báo → không gửi (tránh spam)

    items = [
        f"Hoàn thành hôm nay: {len(done_today)} việc",
        *[f"   ✓ {t.title} ({_who(t)})" for t in done_today[:MAX_LISTED]],
        f"Đang làm: {len(open_tasks)} việc (mới thêm hôm nay: {len(new_today)})",
        f"Quá hạn: {len(overdue)} việc",
    ]
    late: dict[str, list[Task]] = {}
    for t in overdue:
        late.setdefault(_who(t), []).append(t)
    for who, ts in sorted(late.items(), key=lambda kv: -len(kv[1])):
        shown = ", ".join(f"{t.title} (hạn {t.due_date:%d/%m})" for t in ts[:3])
        more = f" và {len(ts) - 3} việc khác" if len(ts) > 3 else ""
        items.append(f"   ! {who}: {len(ts)} việc trễ — {shown}{more}")

    text, html_body = render(
        title=f"Tổng kết ngày {today:%d/%m/%Y}",
        intro=f"Tình hình công việc của nhóm “{ws.name}” hôm nay:",
        items=items,
        button_text="Mở nhóm trên MeetFlow",
        button_url=app_link(f"/workspaces/{ws.id}"),
    )
    subject = f"[MeetFlow] Tổng kết {today:%d/%m} – nhóm “{ws.name}”: {len(done_today)} xong · {len(overdue)} quá hạn"
    return Email(owner.id, owner.email, subject, text, html_body)


def send_daily_digests(today: date) -> int:
    """Gửi email tổng kết cho mọi nhóm cần gửi. Trả về số email đã tạo."""
    with SessionLocal() as db:
        emails = [e for ws in db.scalars(select(Workspace)).all() if (e := build_digest(db, ws, today))]
    send_all(emails)
    log.info("Tổng kết cuối ngày %s: %d email", today, len(emails))
    return len(emails)


def run_if_due(redis_conn, now: datetime | None = None) -> bool:
    """Gọi mỗi phút: đã tới giờ tổng kết và hôm nay chưa gửi → gửi. Trả về True nếu lần này đã gửi."""
    now = now or datetime.now()
    if now.hour < get_settings().DAILY_DIGEST_HOUR:
        return False
    key = DIGEST_LOCK.format(now.date().isoformat())
    if not redis_conn.set(key, "1", nx=True, ex=2 * 24 * 3600):
        return False  # hôm nay đã gửi (hoặc tiến trình khác đang gửi)
    try:
        send_daily_digests(now.date())
    except Exception:
        # Lỗi chỉ có thể tới từ lúc ĐỌC CSDL (gửi từng email không bao giờ ném lỗi — xem `send_email`),
        # tức là chưa email nào được gửi → nhả khóa để phút sau thử lại. Trước 28/12 khóa vẫn nằm đó
        # nên CSDL trục trặc đúng 18:00 là nhóm mất tổng kết cả ngày.
        with contextlib.suppress(Exception):  # Redis cũng đang lỗi thì đành chịu, đừng che mất lỗi gốc
            redis_conn.delete(key)
        raise
    return True
