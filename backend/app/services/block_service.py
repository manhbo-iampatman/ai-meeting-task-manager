"""Danh sách chặn của nhóm (lỗi nặng #2, rà soát 01/12).

Trước đây: trưởng nhóm XÓA một người khỏi nhóm, nhưng người đó vẫn giữ link mời `/join/<mã>` hoặc link phòng
họp cũ → bấm lại là vào nhóm ngay (vì link phòng họp hoạt động như link mời). Việc "xóa" gần như vô tác dụng.

Bây giờ:
- Trưởng nhóm xóa ai thì id người đó vào `workspaces.blocked_user_ids` (tự rời nhóm thì KHÔNG bị chặn).
- Người bị chặn không vào lại được bằng link mời, link phòng họp đang mở, kể cả phòng mở sau này.
- Muốn cho vào lại: trưởng nhóm mời lại bằng EMAIL. Có lời mời đang chờ thì được vào (bằng nút Chấp nhận
  hoặc bằng link), và vào xong thì tự gỡ khỏi danh sách chặn.
"""

from fastapi import HTTPException, status
from sqlalchemy import all_, func, literal, select, update
from sqlalchemy.orm import Session

from app.models import Notification, Workspace

BLOCKED_JOIN_MESSAGE = (
    "Bạn đã bị xóa khỏi nhóm này nên không vào lại được bằng link mời. "
    "Hãy nhờ trưởng nhóm mời lại bằng email."
)
BLOCKED_ROOM_MESSAGE = (
    "Bạn đã bị xóa khỏi nhóm này nên không vào được phòng họp. "
    "Hãy nhờ trưởng nhóm mời lại bằng email."
)


def has_pending_invite(db: Session, workspace_id: int, user_id: int) -> bool:
    """Trưởng nhóm đã mời lại người này bằng email và lời mời còn đang chờ."""
    rows = db.scalars(
        select(Notification).where(Notification.user_id == user_id, Notification.type == "workspace_invite")
    ).all()
    return any(n.payload.get("workspace_id") == workspace_id and n.payload.get("status") == "pending" for n in rows)


def is_blocked(ws: Workspace, user_id: int) -> bool:
    return user_id in (ws.blocked_user_ids or [])


def is_refused(db: Session, ws: Workspace, user_id: int, *, extra_blocked: bool = False) -> bool:
    """Đang bị chặn (ở nhóm, hoặc `extra_blocked` — danh sách cũ của phòng họp) và chưa được mời lại."""
    return (is_blocked(ws, user_id) or extra_blocked) and not has_pending_invite(db, ws.id, user_id)


def require_not_blocked(db: Session, ws: Workspace, user_id: int, message: str, *, extra_blocked: bool = False) -> None:
    """Bị chặn mà chưa được mời lại → 403."""
    if is_refused(db, ws, user_id, extra_blocked=extra_blocked):
        raise HTTPException(status.HTTP_403_FORBIDDEN, message)


def block(db: Session, workspace_id: int, user_id: int) -> None:
    """Thêm vào danh sách chặn — một câu SQL duy nhất, hai lần xóa cùng lúc không ghi đè lẫn nhau."""
    db.execute(
        update(Workspace)
        .where(Workspace.id == workspace_id, literal(user_id) != all_(Workspace.blocked_user_ids))
        .values(blocked_user_ids=func.array_append(Workspace.blocked_user_ids, user_id))
        .execution_options(synchronize_session=False)
    )


def unblock(db: Session, workspace_id: int, user_id: int) -> None:
    """Gỡ khỏi danh sách chặn (đã vào lại nhóm nhờ lời mời qua email)."""
    db.execute(
        update(Workspace)
        .where(Workspace.id == workspace_id)
        .values(blocked_user_ids=func.array_remove(Workspace.blocked_user_ids, user_id))
        .execution_options(synchronize_session=False)
    )
