"""F03: nhóm làm việc, thành viên, mời vào nhóm."""

import logging
import secrets

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.api.deps import DB, CurrentUser, get_membership, require_owner
from app.core import livekit as lk
from app.core.realtime import board_room, manager, publish_event, publish_evict_user, workspace_room
from app.models import (
    Board,
    ExtractedTask,
    Meeting,
    MeetingRoom,
    Notification,
    RoomStatus,
    Task,
    User,
    Workspace,
    WorkspaceMember,
)
from app.schemas.common import UserBrief
from app.schemas.workspace import (
    AddMemberIn,
    BoardBrief,
    JoinIn,
    MemberOut,
    MemberUpdate,
    PendingInviteOut,
    WorkspaceCreate,
    WorkspaceDetail,
    WorkspaceSummary,
    WorkspaceUpdate,
)
from app.services import block_service, meeting_service, room_service
from app.services.board_service import create_board_with_default_columns

log = logging.getLogger(__name__)
router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def _new_invite_code() -> str:
    return secrets.token_urlsafe(9)  # 12 ký tự ngẫu nhiên, khó đoán


def resolve_pending_invites(db: DB, workspace_id: int, user_id: int) -> None:
    """Khi người dùng đã vào nhóm (qua link mời / link phòng họp), tự đóng các lời mời đang chờ."""
    rows = db.scalars(
        select(Notification).where(Notification.user_id == user_id, Notification.type == "workspace_invite")
    ).all()
    for n in rows:
        if n.payload.get("workspace_id") == workspace_id and n.payload.get("status") == "pending":
            n.is_read = True
            n.payload = {**n.payload, "status": "accepted"}


def _pending_invites(db: DB, workspace_id: int) -> list[PendingInviteOut]:
    rows = db.execute(
        select(Notification, User)
        .join(User, User.id == Notification.user_id)
        .where(Notification.type == "workspace_invite")
        .order_by(Notification.created_at.desc())
    ).all()
    out: list[PendingInviteOut] = []
    for n, u in rows:
        if n.payload.get("workspace_id") == workspace_id and n.payload.get("status") == "pending":
            out.append(PendingInviteOut(id=n.id, user=UserBrief.model_validate(u), created_at=n.created_at))
    return out


def _detail(db: DB, ws: Workspace, my_role: str) -> WorkspaceDetail:
    members = db.scalars(
        select(WorkspaceMember)
        .where(WorkspaceMember.workspace_id == ws.id)
        .order_by(WorkspaceMember.joined_at)
    ).all()
    boards = db.scalars(select(Board).where(Board.workspace_id == ws.id).order_by(Board.id)).all()
    invites = _pending_invites(db, ws.id) if my_role == "owner" else []
    return WorkspaceDetail(
        id=ws.id,
        name=ws.name,
        owner_id=ws.owner_id,
        invite_code=ws.invite_code,
        my_role=my_role,
        members=[MemberOut.model_validate(m) for m in members],
        pending_invites=invites,
        boards=[BoardBrief.model_validate(b) for b in boards],
    )


@router.get("", response_model=list[WorkspaceSummary])
def list_my_workspaces(user: CurrentUser, db: DB):
    member_count = (
        select(func.count()).where(WorkspaceMember.workspace_id == Workspace.id).correlate(Workspace).scalar_subquery()
    )
    board_count = select(func.count()).where(Board.workspace_id == Workspace.id).correlate(Workspace).scalar_subquery()
    rows = db.execute(
        select(Workspace, WorkspaceMember.role, member_count, board_count)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user.id)
        .order_by(Workspace.created_at)
    ).all()
    return [
        WorkspaceSummary(id=ws.id, name=ws.name, my_role=role, member_count=mc, board_count=bc)
        for ws, role, mc, bc in rows
    ]


@router.post("", response_model=WorkspaceDetail, status_code=status.HTTP_201_CREATED)
def create_workspace(data: WorkspaceCreate, user: CurrentUser, db: DB):
    ws = Workspace(name=data.name.strip(), owner_id=user.id, invite_code=_new_invite_code())
    db.add(ws)
    db.flush()  # để có ws.id
    db.add(WorkspaceMember(workspace_id=ws.id, user_id=user.id, role="owner", nicknames=[]))
    create_board_with_default_columns(db, ws.id, "Bảng chính")
    db.commit()
    return _detail(db, ws, "owner")


@router.get("/{workspace_id}", response_model=WorkspaceDetail)
def get_workspace(workspace_id: int, user: CurrentUser, db: DB):
    m = get_membership(db, workspace_id, user)
    return _detail(db, m.workspace, m.role)


@router.patch("/{workspace_id}", response_model=WorkspaceDetail)
def rename_workspace(workspace_id: int, data: WorkspaceUpdate, user: CurrentUser, db: DB):
    m = get_membership(db, workspace_id, user)
    require_owner(m)
    m.workspace.name = data.name.strip()
    db.commit()
    return _detail(db, m.workspace, m.role)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace(workspace_id: int, user: CurrentUser, db: DB):
    m = get_membership(db, workspace_id, user)
    require_owner(m)
    meetings = db.scalars(
        select(Meeting).options(selectinload(Meeting.tracks)).where(Meeting.workspace_id == workspace_id)
    ).all()
    rooms = db.scalars(select(MeetingRoom).where(MeetingRoom.workspace_id == workspace_id)).all()
    room_ids = [r.id for r in rooms]
    open_room_codes = [r.code for r in rooms if r.status == RoomStatus.OPEN]
    for mt in meetings:
        for t in mt.tracks:
            db.expunge(t)
        db.expunge(mt)
    db.delete(m.workspace)
    db.commit()
    for mt in meetings:
        meeting_service.delete_audio(mt)
    if room_ids:
        room_service.delete_track_files(room_ids)
    for code in open_room_codes:
        try:
            lk.get_livekit().delete_room(code)
        except lk.LiveKitError as e:
            log.warning("Không đóng được phòng LiveKit %s khi xóa nhóm %s: %s", code, workspace_id, e)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{workspace_id}/invite-code", response_model=WorkspaceDetail)
def regenerate_invite_code(workspace_id: int, user: CurrentUser, db: DB):
    """Đổi mã mời — link cũ hết hiệu lực (khi lỡ để lộ link)."""
    m = get_membership(db, workspace_id, user)
    require_owner(m)
    m.workspace.invite_code = _new_invite_code()
    db.commit()
    return _detail(db, m.workspace, m.role)


@router.post("/join", response_model=WorkspaceDetail)
def join_by_code(data: JoinIn, user: CurrentUser, db: DB):
    ws = db.scalar(select(Workspace).where(Workspace.invite_code == data.invite_code.strip()))
    if ws is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mã mời không hợp lệ hoặc đã bị đổi")
    existing = db.get(WorkspaceMember, (ws.id, user.id))
    if existing is None:
        # Đã bị trưởng nhóm xóa → link mời cũ không còn tác dụng (trừ khi được mời lại bằng email)
        block_service.require_not_blocked(db, ws, user.id, block_service.BLOCKED_JOIN_MESSAGE)
        added = False
        try:
            with db.begin_nested():
                db.add(WorkspaceMember(workspace_id=ws.id, user_id=user.id, role="member", nicknames=[]))
                db.flush()
            added = True
        except IntegrityError:
            existing = db.get(WorkspaceMember, (ws.id, user.id))
            if existing is None:
                raise
        resolve_pending_invites(db, ws.id, user.id)
        block_service.unblock(db, ws.id, user.id)
        db.commit()
        if added:
            publish_event(workspace_room(ws.id), {"type": "members_updated"})
        return _detail(db, ws, existing.role if existing else "member")
    return _detail(db, ws, existing.role)


@router.post("/{workspace_id}/members", response_model=WorkspaceDetail, status_code=status.HTTP_201_CREATED)
def invite_member_by_email(workspace_id: int, data: AddMemberIn, user: CurrentUser, db: DB):
    """Trưởng nhóm gửi lời mời vào nhóm theo email — người nhận bấm Chấp nhận trong Thông báo mới vào nhóm."""
    m = get_membership(db, workspace_id, user)
    require_owner(m)
    # Khóa dòng người được mời để hai request mời song song không tạo trùng lời mời đang chờ
    target = db.scalar(select(User).where(func.lower(User.email) == data.email.lower()).with_for_update(of=User))
    if target is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Email này chưa có tài khoản. Hãy gửi link mời để họ đăng ký rồi tham gia."
        )
    if db.get(WorkspaceMember, (workspace_id, target.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Người này đã ở trong nhóm")

    existing_invites = db.scalars(
        select(Notification).where(Notification.user_id == target.id, Notification.type == "workspace_invite")
    ).all()
    if any(
        n.payload.get("workspace_id") == workspace_id and n.payload.get("status") == "pending"
        for n in existing_invites
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Đã gửi lời mời cho người này rồi, đang chờ họ xác nhận")

    db.add(
        Notification(
            user_id=target.id,
            type="workspace_invite",
            payload={
                "workspace_id": workspace_id,
                "workspace_name": m.workspace.name,
                "inviter_id": user.id,
                "inviter_name": user.full_name,
                "status": "pending",
            },
        )
    )
    db.commit()
    return _detail(db, m.workspace, m.role)


@router.delete("/{workspace_id}/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT)
def cancel_invite(workspace_id: int, invite_id: int, user: CurrentUser, db: DB):
    """Trưởng nhóm thu hồi lời mời đang chờ xác nhận."""
    m = get_membership(db, workspace_id, user)
    require_owner(m)
    n = db.get(Notification, invite_id)
    if (
        n is None
        or n.type != "workspace_invite"
        or n.payload.get("workspace_id") != workspace_id
        or n.payload.get("status") != "pending"
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy lời mời đang chờ")
    db.delete(n)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{workspace_id}/members/{user_id}", response_model=MemberOut)
def update_member(workspace_id: int, user_id: int, data: MemberUpdate, user: CurrentUser, db: DB):
    """Sửa biệt danh: trưởng nhóm sửa cho mọi người, thành viên tự sửa của mình."""
    me = get_membership(db, workspace_id, user)
    if user_id != user.id:
        require_owner(me)
    target = db.get(WorkspaceMember, (workspace_id, user_id))
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy thành viên")
    target.nicknames = data.nicknames
    db.commit()
    db.refresh(target)
    return target


def _push_room_metadata(room_code: str, meta: dict) -> None:
    try:
        lk.get_livekit().set_metadata(room_code, meta)
    except lk.LiveKitError as e:
        log.warning("Không cập nhật được metadata phòng LiveKit %s sau khi đổi chủ phòng: %s", room_code, e)
    except Exception as e:
        log.warning("Lỗi không mong muốn khi cập nhật metadata phòng LiveKit %s: %s", room_code, e)


@router.delete("/{workspace_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(workspace_id: int, user_id: int, user: CurrentUser, db: DB, background: BackgroundTasks):
    """Trưởng nhóm xóa thành viên, hoặc thành viên tự rời nhóm."""
    me = get_membership(db, workspace_id, user)
    if user_id != user.id:
        require_owner(me)
    target = db.get(WorkspaceMember, (workspace_id, user_id))
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy thành viên")
    if target.role == "owner":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Trưởng nhóm không thể rời nhóm (hãy xóa nhóm)")
    # Bỏ giao các việc + đầu việc nháp của người này trong nhóm
    all_board_ids = list(db.scalars(select(Board.id).where(Board.workspace_id == workspace_id)).all())
    affected_board_ids: set[int] = set()
    if all_board_ids:
        affected_board_ids = set(
            db.scalars(
                update(Task)
                .where(Task.board_id.in_(all_board_ids), Task.assignee_id == user_id)
                .values(assignee_id=None)
                .returning(Task.board_id)
            ).all()
        )
    meeting_ids = select(Meeting.id).where(Meeting.workspace_id == workspace_id)
    db.execute(
        update(ExtractedTask)
        .where(ExtractedTask.meeting_id.in_(meeting_ids), ExtractedTask.assignee_id == user_id)
        .values(assignee_id=None)
    )
    # Khóa các phòng họp đang mở của nhóm để chặn tái gia nhập và thu hồi quyền chủ phòng ngay
    open_rooms = db.scalars(
        select(MeetingRoom)
        .where(MeetingRoom.workspace_id == workspace_id, MeetingRoom.status == RoomStatus.OPEN)
        .with_for_update(of=MeetingRoom)
    ).all()
    open_room_actions: list[tuple[str, bool, dict, dict]] = []
    if open_rooms:
        ws = me.workspace
        fallback_host_id: int | None = None
        if ws is not None and ws.owner_id != user_id and db.get(WorkspaceMember, (workspace_id, ws.owner_id)) is not None:
            fallback_host_id = ws.owner_id
        else:
            fallback_host_id = db.scalar(
                select(WorkspaceMember.user_id)
                .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id != user_id)
                .order_by(WorkspaceMember.joined_at)
            )
        for open_room in open_rooms:
            if user_id != user.id:
                # (Danh sách cũ theo từng phòng — giữ lại; danh sách chặn của NHÓM bên dưới mới là chính)
                kicked = list(open_room.kicked_user_ids or [])
                if user_id not in kicked:
                    # Gán list mới để SQLAlchemy nhận biết thay đổi trên cột ARRAY(Integer)
                    open_room.kicked_user_ids = [*kicked, user_id]
            host_changed = False
            if open_room.host_id == user_id:
                open_room.host_id = fallback_host_id
                open_room.host_absent_since = None
                host_changed = True
            open_room_actions.append(
                (
                    open_room.code,
                    host_changed,
                    room_service.metadata(open_room),
                    {
                        "type": "room_updated",
                        "room_code": open_room.code,
                        "status": open_room.status,
                        "recording": open_room.recording,
                        "host_id": open_room.host_id,
                    },
                )
            )
    if user_id != user.id:
        # Trưởng nhóm xóa (không phải tự rời) → chặn vào lại bằng link mời / link phòng họp, kể cả phòng mở sau này
        block_service.block(db, workspace_id, user_id)
    db.delete(target)
    db.commit()
    # Ngắt ngay mọi WebSocket của thành viên vừa rời/bị xóa để không lộ sự kiện nhóm hoặc mã phòng họp
    for room in (workspace_room(workspace_id), *(board_room(bid) for bid in all_board_ids)):
        publish_evict_user(room, user_id)
        background.add_task(manager.evict_user, room, user_id)
    # Đuổi ngay khỏi phòng họp LiveKit đang mở và cập nhật metadata chủ phòng mới (nếu đổi)
    for room_code, host_changed, room_meta, room_event in open_room_actions:
        background.add_task(lk.remove_participant, room_code, str(user_id))
        if host_changed:
            background.add_task(_push_room_metadata, room_code, room_meta)
            publish_event(workspace_room(workspace_id), room_event)
    publish_event(workspace_room(workspace_id), {"type": "members_updated"})
    for bid in sorted(affected_board_ids):
        publish_event(board_room(bid), {"type": "board_updated", "board_id": bid})
    return Response(status_code=status.HTTP_204_NO_CONTENT)
