"""F08: tạo thông báo khi được giao việc và khi việc sắp đến hạn / quá hạn.
F23 / F24 (02/12/2026): email "bạn được giao việc" từ cuộc họp, chuông + email "X đã hoàn thành"."""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Board, BoardColumn, Meeting, Notification, Task, User, WorkspaceMember
from app.services.email_service import Email, app_link, render, wants_email


def notify_assigned(db: Session, task: Task, board: Board, actor: User) -> None:
    """Báo cho người được giao việc (trừ khi tự giao cho chính mình)."""
    if task.assignee_id is None or task.assignee_id == actor.id:
        return
    db.add(
        Notification(
            user_id=task.assignee_id,
            type="task_assigned",
            payload={
                "task_id": task.id,
                "task_title": task.title,
                "board_id": board.id,
                "board_name": board.name,
                "workspace_id": board.workspace_id,
                "actor_name": actor.full_name,
                "due_date": task.due_date.isoformat() if task.due_date else None,
            },
        )
    )


def generate_due_notifications(db: Session, user: User, today: date | None = None) -> None:
    """Sinh thông báo hạn chót cho các việc của user (gọi mỗi khi user xem thông báo).

    Cách "lười" (lazy) này không cần tiến trình chạy định kỳ (cron). Mỗi việc chỉ
    được báo 1 lần cho mỗi loại (sắp hạn / quá hạn) và mỗi hạn chót.
    """
    today = today or date.today()
    rows = db.execute(
        select(Task, Board)
        .join(BoardColumn, Task.column_id == BoardColumn.id)
        .join(Board, Task.board_id == Board.id)
        .join(
            WorkspaceMember,
            (WorkspaceMember.workspace_id == Board.workspace_id) & (WorkspaceMember.user_id == user.id),
        )
        .where(
            Task.assignee_id == user.id,
            Task.due_date.is_not(None),
            Task.due_date <= today + timedelta(days=1),
            BoardColumn.is_done.is_(False),
        )
    ).all()
    if not rows:
        return

    # Tuần tự hóa theo user để các request GET /notifications đồng thời không sinh trùng thông báo
    db.scalar(select(User.id).where(User.id == user.id).with_for_update())

    existing = {
        (n.type, n.payload.get("task_id"), n.payload.get("due_date"))
        for n in db.scalars(
            select(Notification).where(
                Notification.user_id == user.id, Notification.type.in_(["task_due_soon", "task_overdue"])
            )
        )
    }
    for task, board in rows:
        ntype = "task_overdue" if task.due_date < today else "task_due_soon"
        key = (ntype, task.id, task.due_date.isoformat())
        if key in existing:
            continue
        existing.add(key)
        db.add(
            Notification(
                user_id=user.id,
                type=ntype,
                payload={
                    "task_id": task.id,
                    "task_title": task.title,
                    "board_id": board.id,
                    "board_name": board.name,
                    "workspace_id": board.workspace_id,
                    "due_date": task.due_date.isoformat(),
                },
            )
        )
    db.commit()


def _due(d: date | None) -> str:
    return f" — hạn {d:%d/%m/%Y}" if d else ""


def meeting_assignment_emails(db: Session, meeting: Meeting, board: Board, created: list[Task], actor: User) -> list[Email]:
    """F23: sau "Đẩy lên bảng", mỗi người được giao nhận MỘT email liệt kê việc của chính mình (không thấy việc người khác).

    Bỏ qua: người tự giao cho mình, việc giao theo tên chữ (chưa có tài khoản → không biết email), người tắt email.
    """
    by_user: dict[int, list[Task]] = {}
    for t in created:
        if t.assignee_id is not None and t.assignee_id != actor.id:
            by_user.setdefault(t.assignee_id, []).append(t)
    emails: list[Email] = []
    for uid, tasks in by_user.items():
        u = db.get(User, uid)
        if not wants_email(u):
            continue
        items = [f"{t.title}{_due(t.due_date)}{' (ưu tiên cao)' if t.priority == 'high' else ''}" for t in tasks]
        text, html_body = render(
            title=f"Bạn được giao {len(tasks)} việc",
            intro=(
                f"{actor.full_name} vừa đưa việc từ cuộc họp “{meeting.title}” ({meeting.meeting_date:%d/%m/%Y}) "
                f"lên bảng “{board.name}”. Việc của bạn:"
            ),
            items=items,
            button_text="Mở bảng công việc",
            button_url=app_link(f"/boards/{board.id}"),
        )
        emails.append(
            Email(uid, u.email, f"[MeetFlow] Bạn được giao {len(tasks)} việc từ cuộc họp “{meeting.title}”", text, html_body)
        )
    return emails


def track_completion(db: Session, task: Task, board: Board, actor: User, was_done: bool, now_done: bool) -> list[Email]:
    """Thẻ đổi cột: ghi lúc hoàn thành; vừa VÀO cột hoàn thành → báo người giao việc (F24, chuông + email).

    "Người giao việc" = người tạo thẻ (thẻ từ cuộc họp: người đã bấm "Đẩy lên bảng"). Không báo khi người đó tự kéo
    thẻ của mình, hoặc đã không còn trong nhóm. Trả về email cần gửi (gửi SAU khi commit).
    """
    if now_done == was_done:
        return []
    if not now_done:
        task.completed_at = None  # kéo ra khỏi cột hoàn thành → coi như chưa xong
        return []
    task.completed_at = datetime.now(timezone.utc)
    creator_id = task.created_by
    if creator_id is None or creator_id == actor.id:
        return []
    if db.get(WorkspaceMember, (board.workspace_id, creator_id)) is None:
        return []
    db.add(
        Notification(
            user_id=creator_id,
            type="task_completed",
            payload={
                "task_id": task.id,
                "task_title": task.title,
                "board_id": board.id,
                "board_name": board.name,
                "workspace_id": board.workspace_id,
                "actor_name": actor.full_name,
            },
        )
    )
    creator = db.get(User, creator_id)
    if not wants_email(creator):
        return []
    text, html_body = render(
        title="Việc đã hoàn thành",
        intro=f"{actor.full_name} vừa chuyển việc bạn giao sang cột hoàn thành trên bảng “{board.name}”:",
        items=[f"{task.title}{_due(task.due_date)}"],
        button_text="Xem thẻ",
        button_url=app_link(f"/boards/{board.id}?task={task.id}"),
    )
    return [Email(creator_id, creator.email, f"[MeetFlow] {actor.full_name} đã hoàn thành “{task.title}”", text, html_body)]

