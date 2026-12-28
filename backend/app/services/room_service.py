"""Nghiệp vụ phòng họp trực tuyến "Online Meeting" (Giai đoạn 6).

    mở phòng ──► mọi người vào (cấp vé LiveKit) ──► chủ phòng "Bắt đầu ghi"
        ──► trình duyệt MỖI NGƯỜI tự ghi mic của mình, gửi dần từng khúc lên đây
        ──► kết thúc phòng ──► chờ ghi âm về đủ (tối đa 2 phút) ──► worker nhận dạng từng người
        ──► bản ghi có tên người nói ──► pipeline GĐ4–5 như mọi cuộc họp khác

Các hàm ở đây chỉ `flush`, route / tác vụ nền gọi `commit`.
"""

import logging
import secrets
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import livekit as lk
from app.core.config import get_settings
from app.core.realtime import publish_event, workspace_room
from app.models import Meeting, MeetingRoom, MeetingStatus, MeetingTrack, RoomStatus, User, Workspace, WorkspaceMember
from app.services import meeting_service

log = logging.getLogger(__name__)

MAX_CHUNK_BYTES = 8 * 1024 * 1024  # một khúc ~5 giây chỉ vài chục KB; 8MB là quá thừa
WAITING_NOTE = "Đang chờ ghi âm của mọi người gửi về…"


def now_utc() -> datetime:
    return datetime.now(UTC)


# ---------- Quyền ----------


def is_member(db: Session, workspace_id: int, user_id: int) -> bool:
    return db.get(WorkspaceMember, (workspace_id, user_id)) is not None


def _active_member_ids(db: Session, workspace_id: int) -> set[int]:
    return set(
        db.scalars(
            select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace_id)
        ).all()
    )


def _fallback_host_id(
    db: Session, workspace_id: int, candidates: list[int], active_members: set[int]
) -> int | None:
    """Chọn chủ phòng hợp lệ mới: ưu tiên người vào sớm nhất đang trong phòng và còn trong nhóm,
    nếu không có thì giao cho trưởng nhóm hoặc thành viên còn lại."""
    for uid in candidates:
        if uid in active_members:
            return uid
    ws = db.get(Workspace, workspace_id)
    if ws is not None and ws.owner_id in active_members:
        return ws.owner_id
    if active_members:
        return db.scalar(
            select(WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == workspace_id)
            .order_by(WorkspaceMember.joined_at)
        )
    return None


def can_control(db: Session, room: MeetingRoom, user: User) -> bool:
    """Ai được bắt đầu / dừng ghi và kết thúc phòng: chủ phòng + trưởng nhóm (phải đang là thành viên)."""
    if not is_member(db, room.workspace_id, user.id):
        return False
    if room.host_id == user.id:
        return True
    ws = db.get(Workspace, room.workspace_id)
    return ws is not None and ws.owner_id == user.id


def require_control(db: Session, room: MeetingRoom, user: User) -> None:
    if not can_control(db, room, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Chỉ chủ phòng hoặc trưởng nhóm được làm thao tác này")


# ---------- Mở phòng / vào phòng ----------


def get_open_room(db: Session, workspace_id: int) -> MeetingRoom | None:
    return db.scalar(
        select(MeetingRoom).where(MeetingRoom.workspace_id == workspace_id, MeetingRoom.status == RoomStatus.OPEN)
    )


def get_room_by_code(db: Session, code: str) -> MeetingRoom:
    room = db.scalar(select(MeetingRoom).where(MeetingRoom.code == code.strip()))
    if room is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Link phòng họp không đúng")
    return room


def _lock_room(db: Session, room_id: int) -> MeetingRoom | None:
    """Khóa hàng MeetingRoom (`FOR UPDATE OF meeting_rooms`) và nạp lại dữ liệu mới nhất từ CSDL."""
    room = db.scalar(
        select(MeetingRoom)
        .where(MeetingRoom.id == room_id)
        .with_for_update(of=MeetingRoom)
        .execution_options(populate_existing=True)
    )
    if room is not None:
        db.expire(room, ["tracks"])
    return room


def metadata(room: MeetingRoom) -> dict:
    """Thông tin phòng gửi cho mọi trình duyệt qua LiveKit: trạng thái ghi âm."""
    return {
        "recording": room.recording,
        "recording_started_at": room.recording_started_at.isoformat() if room.recording_started_at else None,
        "host_id": room.host_id,  # đổi chủ phòng → mọi trình duyệt trong phòng biết ngay
    }


def notify_room(room: MeetingRoom) -> None:
    """Báo cho mọi người đang mở trang nhóm: nút "Online Meeting" ↔ "Tham gia phòng"."""
    publish_event(
        workspace_room(room.workspace_id),
        {
            "type": "room_updated",
            "room_code": room.code,
            "status": room.status,
            "recording": room.recording,
            "host_id": room.host_id,
        },
    )


def open_room(db: Session, workspace_id: int, user: User, title: str | None) -> tuple[MeetingRoom, bool]:
    """Mở phòng cho nhóm. Nhóm đang có phòng mở → trả về chính phòng đó (không tạo phòng thứ hai).

    Trả về (phòng, vừa_tạo_mới).
    """
    existing = get_open_room(db, workspace_id)
    if existing:
        return existing, False

    code = secrets.token_urlsafe(9)  # 12 ký tự ngẫu nhiên, khó đoán — như mã mời nhóm
    room = MeetingRoom(
        workspace_id=workspace_id,
        code=code,
        title=(title or "").strip() or f"Online Meeting {datetime.now().strftime('%d/%m/%Y %H:%M')}",
        host_id=user.id,
        status=RoomStatus.OPEN,
    )
    db.add(room)
    try:
        db.flush()
    except IntegrityError:
        # Hai người bấm cùng lúc: chỉ mục duy nhất "một phòng mở mỗi nhóm" chặn người đến sau
        db.rollback()
        existing = get_open_room(db, workspace_id)
        if existing:
            return existing, False
        raise
    try:
        lk.get_livekit().create_room(code, metadata(room))
    except lk.LiveKitError as e:
        db.rollback()
        log.error("Không tạo được phòng LiveKit: %s", e)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            # Đang dùng LiveKit Cloud thì không có Docker nào để bật (câu ngắn do người dùng chọn 28/12);
            # chi tiết kỹ thuật nằm ở trang Trạng thái hệ thống (`routes/health.py`).
            "Không kết nối được máy chủ phòng họp. Hãy thử lại sau ít phút."
            if lk.is_remote()
            else "Chưa bật máy chủ phòng họp (LiveKit). Hãy mở Docker Desktop rồi chạy: docker compose --profile lan up -d",
        ) from e
    return room, True


def join_room(db: Session, room: MeetingRoom, user: User) -> tuple[str, bool]:
    """Cấp vé vào phòng. Người chưa ở trong nhóm → tự thêm vào nhóm (link phòng hoạt động như
    link mời, giống Google Meet). Trả về (vé LiveKit, vừa_vào_nhóm)."""
    if room.status != RoomStatus.OPEN:
        raise HTTPException(status.HTTP_410_GONE, "Phòng họp này đã kết thúc")

    joined_workspace = False
    if not is_member(db, room.workspace_id, user.id):
        from app.models import Notification, Workspace
        from app.services import block_service

        # Bị trưởng nhóm xóa khỏi nhóm → link phòng họp (đang mở hay mở sau này) không cho vào lại,
        # trừ khi trưởng nhóm đã mời lại bằng email
        ws = db.get(Workspace, room.workspace_id)
        if ws is not None:
            block_service.require_not_blocked(
                db,
                ws,
                user.id,
                block_service.BLOCKED_ROOM_MESSAGE,
                extra_blocked=user.id in (room.kicked_user_ids or []),
            )

        try:
            with db.begin_nested():
                db.add(WorkspaceMember(workspace_id=room.workspace_id, user_id=user.id, role="member", nicknames=[]))
                for n in db.scalars(
                    select(Notification).where(Notification.user_id == user.id, Notification.type == "workspace_invite")
                ):
                    if n.payload.get("workspace_id") == room.workspace_id and n.payload.get("status") == "pending":
                        n.is_read = True
                        n.payload = {**n.payload, "status": "accepted"}
                block_service.unblock(db, room.workspace_id, user.id)
                db.flush()
            joined_workspace = True
        except IntegrityError:
            # Người ngoài nhóm bấm đúp vào phòng qua link mời → request song song đã thêm thành viên rồi
            if db.get(WorkspaceMember, (room.workspace_id, user.id)) is None:
                raise

    # Phòng đủ người thì báo lỗi dễ hiểu ngay ở đây (LiveKit cũng tự chặn ở tầng dưới)
    try:
        inside = lk.get_livekit().participant_ids(room.code)
    except lk.LiveKitError as e:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Không kết nối được máy chủ phòng họp (LiveKit). Hãy kiểm tra Docker.",
        ) from e
    limit = get_settings().ROOM_MAX_PARTICIPANTS
    if inside is not None and user.id not in inside and len(inside) >= limit:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Phòng đã đủ {limit} người")

    if room.first_joined_at is None:
        room.first_joined_at = now_utc()
        db.flush()
    return lk.create_join_token(room.code, user.id, user.full_name), joined_workspace


# ---------- Chủ phòng rời phòng / vắng mặt ----------


def transfer_host(db: Session, room: MeetingRoom, new_host_id: int | None) -> None:
    """Nhượng quyền chủ phòng. Chủ phòng mới được bắt đầu / dừng ghi, kết thúc phòng, và sau buổi
    họp là người được duyệt đầu việc (cùng với trưởng nhóm)."""
    locked = _lock_room(db, room.id)
    if locked is None or locked.status != RoomStatus.OPEN:
        return
    room = locked
    room.host_id = new_host_id
    room.host_absent_since = None
    db.commit()  # chốt CSDL trước khi báo qua LiveKit để trình duyệt hỏi lại thấy ngay chủ phòng mới
    _push_metadata(room)


def leave_room(db: Session, room: MeetingRoom, user: User) -> Meeting | None:
    """Người dùng chủ động bấm "Rời phòng".

    - Không phải chủ phòng → không có gì để làm (LiveKit tự biết người đó đã rời).
    - Chủ phòng rời, phòng còn thành viên hợp lệ → NGAY LẬP TỨC nhượng quyền cho người vào sớm nhất còn lại.
    - Chủ phòng là thành viên hợp lệ cuối cùng → rời là kết thúc buổi họp luôn.

    Trả về cuộc họp nếu phòng vừa kết thúc và có ghi âm.
    """
    if room.status != RoomStatus.OPEN or room.host_id != user.id:
        return None
    room_id, code = room.id, room.code
    try:
        inside = lk.get_livekit().participant_ids(code) or []
    except lk.LiveKitError:
        return None  # không hỏi được LiveKit → để tác vụ nền xử lý sau (chủ phòng vắng 1 phút)
    locked = _lock_room(db, room_id)
    if locked is None or locked.status != RoomStatus.OPEN or locked.host_id != user.id:
        return None
    active_members = _active_member_ids(db, locked.workspace_id)
    stale_non_members = [uid for uid in inside if uid not in active_members]
    others = [uid for uid in inside if uid != user.id and uid in active_members]
    if others:
        transfer_host(db, locked, others[0])
        for uid in stale_non_members:
            lk.remove_participant(code, str(uid))
        return None
    if locked.host_id not in active_members:
        locked.host_id = _fallback_host_id(db, locked.workspace_id, [], active_members)
        db.flush()
    return end_room(db, locked)


# ---------- Ghi âm ----------


def _push_metadata(room: MeetingRoom) -> None:
    try:
        lk.get_livekit().set_metadata(room.code, metadata(room))
    except lk.LiveKitError as e:  # trình duyệt vẫn biết qua lần hỏi trạng thái định kỳ
        log.warning("Không báo được trạng thái ghi âm cho phòng %s: %s", room.code, e)


def start_recording(db: Session, room: MeetingRoom) -> None:
    locked = _lock_room(db, room.id)
    if locked is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Link phòng họp không đúng")
    room = locked
    if room.status != RoomStatus.OPEN:
        raise HTTPException(status.HTTP_410_GONE, "Phòng họp này đã kết thúc")
    if room.recording == "on":
        raise HTTPException(status.HTTP_409_CONFLICT, "Phòng đang được ghi âm rồi")
    if room.recording == "stopped":
        raise HTTPException(status.HTTP_409_CONFLICT, "Buổi họp này đã dừng ghi âm, không ghi lại được")
    room.recording_started_at = now_utc()
    # QUAN TRỌNG: phải commit TRƯỚC khi gọi LiveKit Cloud. Nếu đẩy metadata trước khi commit,
    # LiveKit Cloud phát WebSocket "recording=on" về trình duyệt ngay giữa chừng cuộc gọi HTTPS,
    # trình duyệt lập tức gọi POST /tracks trong khi transaction ở đây chưa commit → bị 409!
    db.commit()
    _push_metadata(room)


def stop_recording(db: Session, room: MeetingRoom) -> None:
    locked = _lock_room(db, room.id)
    if locked is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Link phòng họp không đúng")
    room = locked
    if room.status != RoomStatus.OPEN or room.recording != "on":
        raise HTTPException(status.HTTP_409_CONFLICT, "Phòng không ở trạng thái đang ghi âm")
    room.recording_stopped_at = now_utc()
    db.commit()
    _push_metadata(room)


# ---------- Ghi âm của từng người (track) ----------


def tracks_root(room_id: int) -> Path:
    p = meeting_service.upload_root() / "rooms" / str(room_id)
    p.mkdir(parents=True, exist_ok=True)
    return p


def track_abspath(track: MeetingTrack) -> Path | None:
    return meeting_service.upload_root() / track.audio_path if track.audio_path else None


def create_track(db: Session, room: MeetingRoom, user: User, mime: str, elapsed_ms: int) -> MeetingTrack:
    """Trình duyệt vừa bắt đầu ghi mic → mở một track. `elapsed_ms` = máy ghi đã chạy được bao lâu
    (đo bằng đồng hồ của trình duyệt) → suy ra thời điểm bắt đầu theo đồng hồ MÁY CHỦ, để mọi
    track dùng chung một đồng hồ dù máy mỗi người lệch giờ nhau."""
    # Khóa MeetingRoom để đồng bộ với end_room (tránh tạo track mồ côi meeting_id=None)
    locked = _lock_room(db, room.id)
    if locked is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Link phòng họp không đúng")
    room = locked
    if not is_member(db, room.workspace_id, user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không còn là thành viên của nhóm")
    if room.recording != "on" or room.status != RoomStatus.OPEN:
        raise HTTPException(status.HTTP_409_CONFLICT, "Phòng không ở trạng thái đang ghi âm")
    started = now_utc() - timedelta(milliseconds=max(0, min(elapsed_ms, 60_000)))
    track = MeetingTrack(
        room_id=room.id,
        user_id=user.id,
        speaker_name=user.full_name[:100],
        started_at=max(started, room.recording_started_at),
        audio_mime=mime[:100] or "audio/webm",
    )
    db.add(track)
    db.flush()
    ext = ".m4a" if "mp4" in mime or "aac" in mime else ".ogg" if "ogg" in mime else ".webm"
    dest = tracks_root(room.id) / f"track_{track.id}{ext}"
    dest.write_bytes(b"")  # luôn bắt đầu từ file rỗng (không nối vào file cũ trùng tên)
    track.audio_path = str(dest.relative_to(meeting_service.upload_root()))
    db.flush()
    return track


def append_chunk(db: Session, track_id: int, user: User | int, seq: int, data: bytes) -> int:
    """Nối một khúc ghi âm vào file của track. Trả về số thứ tự khúc tiếp theo đang chờ.

    Gửi lại khúc đã nhận (mạng chập chờn, trình duyệt gửi lại) → bỏ qua, không nối hai lần
    (idempotent). Gửi nhảy cóc → từ chối, trình duyệt gửi lại từ đúng khúc đang chờ.
    """
    user_id = user.id if isinstance(user, User) else user
    # Khóa dòng trong lúc nối: hai request cho cùng track không ghi chồng lên nhau
    track = db.scalar(select(MeetingTrack).where(MeetingTrack.id == track_id).with_for_update(of=MeetingTrack))
    if track is None or track.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy bản ghi âm")
    workspace_id = db.scalar(select(MeetingRoom.workspace_id).where(MeetingRoom.id == track.room_id))
    if workspace_id is None or not is_member(db, workspace_id, user_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không còn là thành viên của nhóm")
    if track.finished:
        raise HTTPException(status.HTTP_409_CONFLICT, "Bản ghi đã kết thúc, không thể gửi thêm")
    if seq < track.next_seq:
        return track.next_seq
    if seq > track.next_seq:
        raise HTTPException(status.HTTP_409_CONFLICT, {"expected_seq": track.next_seq})
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Khúc ghi âm rỗng")
    if len(data) > MAX_CHUNK_BYTES or track.size + len(data) > meeting_service.MAX_UPLOAD_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Ghi âm quá lớn")
    path = track_abspath(track)
    assert path is not None
    orig_size = path.stat().st_size if path.exists() else 0
    try:
        with path.open("ab") as f:
            f.write(data)
            f.flush()
        track.size += len(data)
        track.next_seq += 1
        db.commit()
    except Exception:
        db.rollback()
        try:
            with path.open("r+b") as f:
                f.truncate(orig_size)
        except OSError:
            log.warning("Không cắt lại được file %s về %d byte sau lỗi lưu DB", path, orig_size)
        raise
    return track.next_seq


def finish_track(db: Session, track_id: int, user: User) -> MeetingTrack:
    room_id = db.scalar(select(MeetingTrack.room_id).where(MeetingTrack.id == track_id))
    if room_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy bản ghi âm")
    # Khóa MeetingRoom trước rồi mới khóa MeetingTrack để cùng thứ tự khóa với end_room/try_finalize,
    # đồng thời chờ mọi append_chunk đang chạy commit xong trước khi đánh dấu finished.
    room = _lock_room(db, room_id)
    track = db.scalar(
        select(MeetingTrack)
        .where(MeetingTrack.id == track_id)
        .with_for_update(of=MeetingTrack)
        .execution_options(populate_existing=True)
    )
    if track is None or track.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy bản ghi âm")
    if room is None or not is_member(db, room.workspace_id, user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không còn là thành viên của nhóm")
    track.finished = True
    if track.meeting_id is None and room.meeting_id is not None:
        track.meeting_id = room.meeting_id
    db.flush()
    return track


# ---------- Kết thúc phòng ----------


def end_room(db: Session, room: MeetingRoom) -> Meeting | None:
    """Đóng phòng cho mọi người. Có ghi âm → tạo cuộc họp (nguồn "online"); không ghi âm → không tạo gì.

    Trả về cuộc họp vừa tạo (hoặc None).
    """
    # Khóa hàng MeetingRoom để chống tạo 2 cuộc họp trùng (reconcile vs chủ phòng) và đồng bộ với create_track
    locked = _lock_room(db, room.id)
    if locked is None:
        return None
    room = locked
    if room.status == RoomStatus.ENDED:
        return db.get(Meeting, room.meeting_id) if room.meeting_id else None
    now = now_utc()
    room.status, room.ended_at = RoomStatus.ENDED, now
    if room.recording == "on":
        room.recording_stopped_at = now

    meeting: Meeting | None = None
    if room.recording_started_at is not None:
        meeting = Meeting(
            workspace_id=room.workspace_id,
            title=room.title,
            meeting_date=room.recording_started_at.astimezone().date(),
            source_type="online",
            status=MeetingStatus.UPLOADED,
            progress=0,
            status_note=WAITING_NOTE,
            created_by=room.host_id,  # chủ phòng = "người tải cuộc họp lên" → được duyệt đầu việc
        )
        db.add(meeting)
        db.flush()
        room.meeting_id = meeting.id
        tracks = db.scalars(
            select(MeetingTrack)
            .where(MeetingTrack.room_id == room.id)
            .order_by(MeetingTrack.id)
            .execution_options(populate_existing=True)
        ).all()
        for t in tracks:
            t.meeting_id = meeting.id
    else:
        room.finalized = True  # không có gì để nhận dạng
    # Chốt CSDL trước khi đóng phòng bên LiveKit (tránh trình duyệt bị ngắt kết nối và hỏi lại trạng thái
    # hoặc gửi nốt khúc cuối trong khi CSDL chưa lưu trạng thái ended / meeting_id)
    db.commit()

    try:
        lk.get_livekit().delete_room(room.code)  # ngắt kết nối mọi người còn trong phòng
    except lk.LiveKitError as e:
        log.warning("Không đóng được phòng LiveKit %s: %s", room.code, e)
    return meeting


def try_finalize(db: Session, room: MeetingRoom) -> bool:
    """Phòng đã kết thúc: đủ ghi âm của mọi người (hoặc đã chờ hết 2 phút) thì đưa vào hàng đợi
    nhận dạng. Trả về True nếu vừa chốt."""
    locked = _lock_room(db, room.id)
    if locked is None or locked.status != RoomStatus.ENDED or locked.finalized:
        return False
    room = locked
    if room.meeting_id is None:
        # Cuộc họp đã bị xóa trong lúc chờ (ON DELETE SET NULL) → đánh dấu xong để reconcile không quét mãi
        room.finalized = True
        db.flush()
        return True

    meeting = db.scalar(
        select(Meeting)
        .where(Meeting.id == room.meeting_id)
        .with_for_update(of=Meeting)
        .execution_options(populate_existing=True)
    )
    if meeting is None:  # cuộc họp đã bị xóa trong lúc chờ
        room.finalized = True
        db.flush()
        return True
    if meeting.status != MeetingStatus.UPLOADED:
        # Cuộc họp đã chuyển sang trạng thái xử lý / xong từ trước → không đẩy vào hàng đợi lần 2
        room.finalized = True
        db.flush()
        return True

    tracks = db.scalars(
        select(MeetingTrack)
        .where(MeetingTrack.room_id == room.id)
        .order_by(MeetingTrack.id)
        .execution_options(populate_existing=True)
    ).all()
    waited = (now_utc() - room.ended_at).total_seconds() if room.ended_at else 0
    # Phải có ít nhất 1 track mới coi là "đủ ghi âm" (tránh all([]) == True báo lỗi ở giây 0)
    all_in = bool(tracks) and all(t.finished for t in tracks)
    if not all_in and waited < get_settings().ROOM_UPLOAD_WAIT_SEC:
        return False

    room.finalized = True
    meeting.status_note = None
    if not any(t.size > 0 for t in tracks):
        meeting.status = MeetingStatus.FAILED
        meeting.error = "Không nhận được ghi âm của ai (không ai bật mic, hoặc trình duyệt chưa gửi kịp)."
        db.flush()
    else:
        # Đẩy room.finalized=True & status_note=None vào cùng transaction mà enqueue_transcription commit trước khi gọi Redis
        db.flush()
        meeting_service.enqueue_transcription(meeting)
    return True


def delete_track_files(room_ids: list[int]) -> None:
    for rid in room_ids:
        shutil.rmtree(meeting_service.upload_root() / "rooms" / str(rid), ignore_errors=True)


# ---------- Tác vụ nền: tự đóng phòng trống, chốt phòng đã kết thúc ----------


def _close_idle_room(db: Session, room: MeetingRoom, why: str) -> None:
    log.info("Phòng %s %s → tự đóng", room.code, why)
    meeting = end_room(db, room)
    db.commit()
    notify_room(room)
    if meeting:
        meeting_service.notify_meeting(meeting)


def reconcile(db: Session) -> None:
    """Chạy định kỳ trong backend (xem app/main.py).

    Với phòng đang mở:
      - Mọi người rời hết quá ROOM_EMPTY_CLOSE_SEC (30 giây) → tự đóng.
        Phòng vừa tạo mà CHƯA ai vào được (lỗi kết nối…) → đóng sau ROOM_UNJOINED_CLOSE_SEC (1 phút).
      - Còn người nhưng chủ phòng vắng quá ROOM_HOST_ABSENT_SEC (1 phút: mất mạng, mất điện…)
        → nhượng quyền chủ phòng cho người vào sớm nhất còn lại.
    Với phòng đã kết thúc: thử chốt ghi âm (đủ ghi âm / hết thời gian chờ).
    """
    s = get_settings()
    # Chỉ đọc (id, code) rồi kết thúc transaction trước khi gọi LiveKit để không giữ snapshot/object cũ
    open_rooms = db.execute(
        select(MeetingRoom.id, MeetingRoom.code).where(MeetingRoom.status == RoomStatus.OPEN)
    ).all()
    db.rollback()

    for room_id, code in open_rooms:
        try:
            inside = lk.get_livekit().participant_ids(code)
        except lk.LiveKitError:
            continue  # LiveKit tạm không trả lời → không vội kết luận phòng trống

        now = now_utc()
        room = _lock_room(db, room_id)
        if room is None or room.status != RoomStatus.OPEN:
            db.rollback()
            continue

        active_members = _active_member_ids(db, room.workspace_id)
        raw_inside = inside or []
        valid_inside = [uid for uid in raw_inside if uid in active_members]
        to_kick: list[int] = [uid for uid in raw_inside if uid not in active_members]

        changed = False
        host_changed = False
        if room.host_id is not None and room.host_id not in active_members:
            old_host_id = room.host_id
            if old_host_id not in to_kick:
                to_kick.append(old_host_id)
            room.host_id = _fallback_host_id(db, room.workspace_id, valid_inside, active_members)
            room.host_absent_since = None
            changed = True
            host_changed = True
            log.info(
                "Phòng %s: chủ phòng %s không còn là thành viên nhóm → chuyển quyền cho user %s",
                room.code,
                old_host_id,
                room.host_id,
            )

        if valid_inside:
            if room.empty_since is not None:
                room.empty_since, changed = None, True
            if room.first_joined_at is None:
                room.first_joined_at, changed = now, True
            if room.host_id in valid_inside:
                if room.host_absent_since is not None:  # chủ phòng đã vào lại kịp → vẫn là chủ phòng
                    room.host_absent_since, changed = None, True
            elif room.host_absent_since is None:
                room.host_absent_since, changed = now, True
            elif (now - room.host_absent_since).total_seconds() >= s.ROOM_HOST_ABSENT_SEC:
                log.info("Phòng %s: chủ phòng vắng quá lâu → nhượng quyền cho user %s", room.code, valid_inside[0])
                room.host_id = valid_inside[0]
                room.host_absent_since = None
                changed = True
                host_changed = True
            if changed:
                meta_to_push = metadata(room) if host_changed else None
                db.commit()
                if host_changed and meta_to_push is not None:
                    try:
                        lk.get_livekit().set_metadata(code, meta_to_push)
                    except lk.LiveKitError as e:
                        log.warning("Không báo được trạng thái ghi âm cho phòng %s: %s", code, e)
                    notify_room(room)
            else:
                db.rollback()
            for uid in to_kick:
                lk.remove_participant(code, str(uid))
            continue

        # --- Không còn thành viên hợp lệ nào trong phòng ---
        closed = False
        if room.first_joined_at is None:  # vừa tạo, người mở chưa kịp lấy vé (hoặc lấy vé bị lỗi)
            if (now - room.created_at).total_seconds() >= s.ROOM_UNJOINED_CLOSE_SEC:
                if changed:
                    db.flush()
                _close_idle_room(db, room, "mở ra mà không ai vào")
                closed = True
        elif room.empty_since is None:
            room.empty_since = now
            changed = True
        elif (now - room.empty_since).total_seconds() >= s.ROOM_EMPTY_CLOSE_SEC:
            if changed:
                db.flush()
            _close_idle_room(db, room, "không còn ai")
            closed = True

        if not closed:
            if changed:
                meta_to_push = metadata(room) if host_changed else None
                db.commit()
                if host_changed and meta_to_push is not None:
                    try:
                        lk.get_livekit().set_metadata(code, meta_to_push)
                    except lk.LiveKitError as e:
                        log.warning("Không báo được trạng thái ghi âm cho phòng %s: %s", code, e)
                    notify_room(room)
            else:
                db.rollback()
            for uid in to_kick:
                lk.remove_participant(code, str(uid))

    pending_ids = db.scalars(
        select(MeetingRoom.id).where(MeetingRoom.status == RoomStatus.ENDED, MeetingRoom.finalized.is_(False))
    ).all()
    for room_id in pending_ids:
        room = db.get(MeetingRoom, room_id)
        if room is None:
            continue
        if try_finalize(db, room):
            if db.in_transaction() or db.new or db.dirty or db.deleted:
                db.commit()
            meeting = db.get(Meeting, room.meeting_id) if room.meeting_id else None
            if meeting:
                db.refresh(meeting)
                meeting_service.notify_meeting(meeting)
        else:
            db.rollback()
