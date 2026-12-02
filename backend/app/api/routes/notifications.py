"""F08: thông báo + xác nhận lời mời vào nhóm."""

from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.api.deps import DB, CurrentUser
from app.api.routes.workspaces import resolve_pending_invites
from app.core.realtime import publish_event, workspace_room
from app.models import Notification, User, Workspace, WorkspaceMember
from app.schemas.common import ORMModel
from app.services import block_service
from app.services.notification_service import generate_due_notifications

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationOut(ORMModel):
    id: int
    type: str
    payload: dict
    is_read: bool
    created_at: datetime


class NotificationList(BaseModel):
    unread_count: int
    items: list[NotificationOut]


@router.get("", response_model=NotificationList)
def list_notifications(user: CurrentUser, db: DB, limit: int = Query(default=30, ge=1, le=100)):
    generate_due_notifications(db, user)
    items = db.scalars(
        select(Notification)
        .where(Notification.user_id == user.id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(limit)
    ).all()
    unread = db.scalar(
        select(func.count()).where(Notification.user_id == user.id, Notification.is_read.is_(False))
    )
    return NotificationList(unread_count=unread or 0, items=[NotificationOut.model_validate(n) for n in items])


@router.post("/{notification_id}/read", response_model=NotificationOut)
def mark_read(notification_id: int, user: CurrentUser, db: DB):
    n = db.get(Notification, notification_id)
    if n is None or n.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy thông báo")
    n.is_read = True
    db.commit()
    db.refresh(n)
    return n


@router.post("/read-all")
def mark_all_read(user: CurrentUser, db: DB):
    db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.is_read.is_(False))
        .values(is_read=True)
    )
    db.commit()
    return {"ok": True}


def _get_invite_notification(notification_id: int, user: User, db: DB) -> Notification:
    n = db.scalar(
        select(Notification)
        .where(
            Notification.id == notification_id,
            Notification.user_id == user.id,
            Notification.type == "workspace_invite",
        )
        .with_for_update()
    )
    if n is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy lời mời tham gia nhóm")
    return n


@router.post("/{notification_id}/accept")
def accept_workspace_invite(notification_id: int, user: CurrentUser, db: DB):
    """Người được mời bấm Chấp nhận → chính thức trở thành thành viên nhóm."""
    n = _get_invite_notification(notification_id, user, db)
    ws_id = int(n.payload.get("workspace_id") or 0)
    ws = db.get(Workspace, ws_id)
    if ws is None:
        if n.payload.get("status") == "pending":
            n.is_read = True
            n.payload = {**n.payload, "status": "expired"}
            db.commit()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nhóm này không còn tồn tại")

    invite_status = n.payload.get("status")
    if invite_status == "declined":
        raise HTTPException(status.HTTP_409_CONFLICT, "Bạn đã từ chối lời mời này trước đó")
    if invite_status == "accepted":
        # Bấm đúp khi VẪN đang là thành viên → 200 idempotent; đã bị xóa/rời nhóm → chặn 409
        if db.get(WorkspaceMember, (ws.id, user.id)) is not None:
            return {"ok": True, "workspace_id": ws.id}
        raise HTTPException(status.HTTP_409_CONFLICT, "Lời mời này đã được sử dụng trước đó")
    if invite_status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Lời mời này không còn hiệu lực")

    added = False
    if db.get(WorkspaceMember, (ws.id, user.id)) is None:
        try:
            with db.begin_nested():
                db.add(WorkspaceMember(workspace_id=ws.id, user_id=user.id, role="member", nicknames=[]))
                db.flush()
            added = True
        except IntegrityError:
            if db.get(WorkspaceMember, (ws.id, user.id)) is None:
                raise

    n.is_read = True
    n.payload = {**n.payload, "status": "accepted"}
    resolve_pending_invites(db, ws.id, user.id)
    # Được trưởng nhóm mời lại bằng email → gỡ khỏi danh sách chặn (nếu trước đó đã bị xóa khỏi nhóm)
    block_service.unblock(db, ws.id, user.id)

    # Báo lại cho người mời biết thành viên mới đã đồng ý vào nhóm
    inviter_id = n.payload.get("inviter_id")
    if added and inviter_id and inviter_id != user.id and db.get(User, int(inviter_id)) is not None:
        db.add(
            Notification(
                user_id=int(inviter_id),
                type="invite_accepted",
                payload={
                    "workspace_id": ws.id,
                    "workspace_name": ws.name,
                    "actor_name": user.full_name,
                },
            )
        )

    db.commit()
    publish_event(workspace_room(ws.id), {"type": "members_updated"})
    return {"ok": True, "workspace_id": ws.id}


@router.post("/{notification_id}/decline")
def decline_workspace_invite(notification_id: int, user: CurrentUser, db: DB):
    """Người được mời bấm Từ chối → đóng lời mời, không thêm vào nhóm."""
    n = _get_invite_notification(notification_id, user, db)
    ws_id = int(n.payload.get("workspace_id") or 0)
    invite_status = n.payload.get("status")
    if invite_status == "accepted":
        raise HTTPException(status.HTTP_409_CONFLICT, "Bạn đã chấp nhận lời mời này rồi")
    if invite_status == "declined":
        return {"ok": True}
    if invite_status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Lời mời này không còn hiệu lực")
    n.is_read = True
    n.payload = {**n.payload, "status": "declined"}
    db.commit()
    if ws_id:
        publish_event(workspace_room(ws_id), {"type": "members_updated"})
    return {"ok": True}
