"""F09–F18: tạo cuộc họp, tải ghi âm / văn bản, theo dõi xử lý, xem & sửa bản ghi, tóm tắt bằng AI,
duyệt đầu việc và đẩy lên bảng."""

from copy import deepcopy
from datetime import date, timedelta

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.ai.llm.base import LLMError
from app.api.deps import DB, CurrentUser, ensure_member_user, get_board_for_member, get_membership
from app.api.routes.boards import board_changed
from app.core.database import SessionLocal
from app.core.security import create_scoped_token, decode_scoped_token
from app.core.realtime import publish_event, workspace_room
from app.ai.postprocess import speaker_merge
from app.models import (
    ExtractedTask,
    ExtractedTaskStatus,
    Meeting,
    MeetingRoom,
    MeetingStatus,
    MeetingTrack,
    User,
    WorkspaceMember,
)
from app.schemas.room import MeetingTrackOut
from app.schemas.meeting import (
    AudioTicketOut,
    ExtractedTaskOut,
    ExtractedTaskUpdate,
    MeetingDetail,
    MeetingOut,
    MeetingUpdate,
    PushIn,
    SummaryOut,
    TranscriptOut,
    TranscriptUpdate,
)
from app.services import meeting_service as svc
from app.services import email_service, notification_service, review_service
from app.services.transcript_polish import polish_transcript_segments

router = APIRouter(tags=["meetings"])


def _get_meeting(db: DB, meeting_id: int, user: User, *, for_update: bool = False) -> Meeting:
    if for_update:
        m = db.scalar(
            select(Meeting)
            .where(Meeting.id == meeting_id)
            .with_for_update(of=Meeting)
            .execution_options(populate_existing=True)
        )
    else:
        m = db.get(Meeting, meeting_id)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy cuộc họp")
    get_membership(db, m.workspace_id, user)
    return m


def _out(m: Meeting) -> MeetingOut:
    out = MeetingOut.model_validate(m)
    out.duration_sec = m.transcript.duration_sec if m.transcript else None
    return out


def _summary_out(m: Meeting) -> SummaryOut | None:
    sm = m.summary
    if sm is None:
        return None
    data = sm.summary or {}
    return SummaryOut(
        topic=data.get("topic") or "",
        key_points=data.get("key_points") or [],
        decisions=data.get("decisions") or [],
        open_issues=data.get("open_issues") or [],
        llm_model=sm.llm_model,
        fallback_from=sm.fallback_from,
        chunk_count=sm.chunk_count,
        processing_sec=sm.processing_sec,
        created_at=sm.created_at,
        # Bản ghi bị sửa sau lần tóm tắt gần nhất → biên bản có thể đã cũ
        stale=bool(m.transcript and m.transcript.updated_at > sm.created_at),
    )


def _draft_out(t: ExtractedTask) -> ExtractedTaskOut:
    out = ExtractedTaskOut.model_validate(t)
    out.task_board_id = t.task.board_id if t.task else None
    return out


def _track_out(t: MeetingTrack) -> MeetingTrackOut:
    return MeetingTrackOut(
        id=t.id,
        user_id=t.user_id,
        speaker_name=t.speaker_name,
        finished=t.finished,
        has_audio=t.size > 0,
        merged=t.merged,
        # Đã nhận dạng xong phần đến muộn nhưng chưa đưa vào bản ghi (bản ghi đã sửa tay / đã tóm tắt)
        pending=bool(t.segments) and not t.merged and not t.has_new_audio,
        stt_error=t.stt_error,
    )


def _detail(m: Meeting, db: DB, user: User) -> MeetingDetail:
    return MeetingDetail(
        tracks=[_track_out(t) for t in m.tracks] if m.source_type == "online" else [],
        **_out(m).model_dump(),
        has_audio=bool(m.audio_path),
        transcript=TranscriptOut.model_validate(m.transcript) if m.transcript else None,
        summary=_summary_out(m),
        extracted_tasks=[_draft_out(t) for t in m.extracted_tasks],
        can_review=review_service.can_review(db, m, user),
    )


@router.get("/workspaces/{workspace_id}/meetings", response_model=list[MeetingOut])
def list_meetings(workspace_id: int, user: CurrentUser, db: DB):
    get_membership(db, workspace_id, user)
    meetings = db.scalars(
        select(Meeting)
        .where(Meeting.workspace_id == workspace_id)
        .order_by(Meeting.meeting_date.desc(), Meeting.id.desc())
    ).all()
    return [_out(m) for m in meetings]


@router.post("/workspaces/{workspace_id}/meetings", response_model=MeetingDetail, status_code=status.HTTP_201_CREATED)
def create_meeting(
    workspace_id: int,
    user: CurrentUser,
    db: DB,
    title: str = Form(min_length=1, max_length=200),
    meeting_date: date = Form(),
    file: UploadFile | None = File(default=None),
    text: str | None = Form(default=None, max_length=500_000),
    recorded: bool = Form(default=False),  # true = ghi âm trực tiếp trên trình duyệt
):
    """Tạo cuộc họp từ 1 trong 3 nguồn: file ghi âm, file .txt, hoặc văn bản dán vào.

    - Ghi âm → lưu file, đưa vào hàng đợi, trả về NGAY (status = queued).
    - Văn bản → tạo bản ghi luôn (status = transcribed).
    """
    get_membership(db, workspace_id, user)
    has_file = file is not None and bool(file.filename)
    has_text = bool(text and text.strip())
    if has_file == has_text:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Hãy chọn 1 file ghi âm HOẶC dán văn bản")

    ext = svc.file_ext(file.filename) if has_file else ""
    if has_file and ext not in svc.AUDIO_EXTS | svc.TEXT_EXTS:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Định dạng không hỗ trợ. Dùng: mp3, m4a, wav, webm, ogg, aac, flac, mp4 hoặc .txt",
        )

    is_audio = has_file and ext in svc.AUDIO_EXTS
    m = Meeting(
        workspace_id=workspace_id,
        title=title.strip(),
        meeting_date=meeting_date,
        source_type=("recording" if recorded else "audio") if is_audio else "text",
        status=MeetingStatus.UPLOADED,
        progress=0,
        created_by=user.id,
    )
    db.add(m)
    db.flush()  # để có m.id đặt tên file

    mid = m.id
    if is_audio:
        svc.save_audio(file, m)
        db.commit()
        svc.enqueue_transcription(m)
    else:
        if has_file:
            raw = file.file.read(5 * 1024 * 1024 + 1)
            if len(raw) > 5 * 1024 * 1024:
                raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "File văn bản quá lớn (tối đa 5MB)")
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "File .txt phải dùng mã hóa UTF-8") from None
        svc.set_transcript_from_text(db, m, text or "")
    if db.in_transaction() or db.new or db.dirty or db.deleted:
        db.commit()
    db.expire_all()
    m = db.get(Meeting, mid)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy cuộc họp")
    svc.notify_meeting(m)
    return _detail(m, db, user)


@router.get("/meetings/{meeting_id}", response_model=MeetingDetail)
def get_meeting(meeting_id: int, user: CurrentUser, db: DB):
    return _detail(_get_meeting(db, meeting_id, user), db, user)


@router.patch("/meetings/{meeting_id}", response_model=MeetingDetail)
def update_meeting(meeting_id: int, data: MeetingUpdate, user: CurrentUser, db: DB):
    m = _get_meeting(db, meeting_id, user, for_update=True)
    review_service.require_reviewer(db, m, user)
    if data.title is not None:
        m.title = data.title.strip()
    if data.meeting_date is not None and data.meeting_date != m.meeting_date:
        # AI đang tóm tắt dùng ngày họp CŨ để tính hạn chót → đổi lúc này thì kết quả sẽ lệch
        if m.status in MeetingStatus.PROCESSING:
            raise HTTPException(status.HTTP_409_CONFLICT, "Cuộc họp đang được xử lý — đổi ngày họp sau khi xong nhé")
        svc.reschedule_draft_dues(m, m.meeting_date, data.meeting_date)
        m.meeting_date = data.meeting_date
    db.commit()
    db.refresh(m)
    svc.notify_meeting(m)
    return _detail(m, db, user)


@router.delete("/meetings/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_meeting(meeting_id: int, user: CurrentUser, db: DB):
    # Kiểm tra quyền đọc trước để người ngoài / không có quyền duyệt không giữ khóa hàng
    m_pre = _get_meeting(db, meeting_id, user)
    review_service.require_reviewer(db, m_pre, user)

    # Khóa theo ĐÚNG thứ tự chuẩn của `finish_track` / `try_finalize` (MeetingRoom → MeetingTrack → Meeting)
    # để tránh deadlock AB-BA với chốt phòng Online Meeting (L2).
    rooms = db.scalars(
        select(MeetingRoom)
        .where(MeetingRoom.meeting_id == meeting_id)
        .order_by(MeetingRoom.id)
        .with_for_update(of=MeetingRoom)
        .execution_options(populate_existing=True)
    ).all()
    tracks = db.scalars(
        select(MeetingTrack)
        .where(MeetingTrack.meeting_id == meeting_id)
        .order_by(MeetingTrack.id)
        .with_for_update(of=MeetingTrack)
        .execution_options(populate_existing=True)
    ).all()
    m = _get_meeting(db, meeting_id, user, for_update=True)
    review_service.require_reviewer(db, m, user)

    # Thu thập đường dẫn cần xóa TRƯỚC `db.delete(m)`, chỉ xóa trên đĩa SAU khi `db.commit()` thành công
    audio_file, room_dirs = svc.collect_audio_targets(
        m, tracks=list(tracks), room_ids={r.id for r in rooms}
    )
    ws_id, mid = m.workspace_id, m.id
    db.delete(m)
    db.commit()
    svc.remove_audio_targets(audio_file, room_dirs)
    publish_event(workspace_room(ws_id), {"type": "meeting_deleted", "meeting_id": mid})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/meetings/{meeting_id}/retry", response_model=MeetingDetail)
def retry_meeting(meeting_id: int, user: CurrentUser, db: DB):
    """Chạy lại chuyển giọng nói (khi lỗi, hoặc muốn chạy lại sau khi đổi mô hình)."""
    m = _get_meeting(db, meeting_id, user, for_update=True)
    review_service.require_reviewer(db, m, user)
    if m.source_type == "online" and m.status == MeetingStatus.UPLOADED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cuộc họp đang chờ ghi âm của mọi người gửi về")
    has_audio = any(t.size > 0 for t in m.tracks) if m.source_type == "online" else bool(m.audio_path)
    if m.source_type == "text" or not has_audio:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cuộc họp này không có file ghi âm")
    if m.status in MeetingStatus.PROCESSING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cuộc họp đang được xử lý")

    prev = (m.status, m.progress, m.error, m.status_note, m.job_id)
    ai_snapshot = svc.snapshot_ai_results(db, m)
    # Xóa biên bản + đầu việc nháp CÙNG transaction đã khóa TRƯỚC khi commit `queued` và đẩy Redis (L1)
    svc.clear_ai_results(db, m)

    def _restore_on_redis_error(session, locked_meeting: Meeting) -> None:
        locked_meeting.status, locked_meeting.progress, locked_meeting.error, locked_meeting.status_note, locked_meeting.job_id = prev
        svc.restore_ai_results(session, locked_meeting, ai_snapshot)

    try:
        svc.enqueue_transcription(m, on_redis_error=_restore_on_redis_error)
    except TypeError as exc:
        if "on_redis_error" not in str(exc):
            raise
        svc.enqueue_transcription(m)

    if db.in_transaction() or db.new or db.dirty or db.deleted:
        db.commit()
    db.expire_all()
    m = db.get(Meeting, meeting_id)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy cuộc họp")
    svc.notify_meeting(m)
    return _detail(m, db, user)


@router.put("/meetings/{meeting_id}/transcript", response_model=MeetingDetail)
def update_transcript(meeting_id: int, data: TranscriptUpdate, user: CurrentUser, db: DB):
    """F12: người dùng sửa lỗi nhận dạng (tên riêng, thuật ngữ...) trước khi đưa cho AI tóm tắt."""
    m = _get_meeting(db, meeting_id, user, for_update=True)
    review_service.require_reviewer(db, m, user)
    if m.transcript is None or m.status in MeetingStatus.PROCESSING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Bản ghi chưa sẵn sàng để sửa")
    segments = [s.model_dump() for s in data.segments if s.text.strip()]
    if not segments:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Bản ghi không được để trống")
    for s in segments:
        s["text"] = s["text"].strip()
    m.transcript.segments = segments
    m.transcript.full_text = speaker_merge.full_text(segments) if m.source_type == "online" else ("\n" if m.source_type == "text" else " ").join(s["text"] for s in segments)
    m.transcript.edited = True
    db.commit()
    db.refresh(m)
    svc.notify_meeting(m)
    return _detail(m, db, user)


@router.post("/meetings/{meeting_id}/polish-transcript", response_model=MeetingDetail)
def polish_transcript(meeting_id: int, user: CurrentUser, db: DB):
    """Nhờ AI (Gemini Flash-Lite) rà lỗi chính tả & thuật ngữ tiếng Anh trên bản ghi (thủ công).

    Tách biệt với pipeline nhận dạng tự động: bảo toàn 100% số lượng câu, tên người nói và mốc thời gian.
    """
    m = _get_meeting(db, meeting_id, user)
    review_service.require_reviewer(db, m, user)
    if m.transcript is None or not m.transcript.segments:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cuộc họp chưa có bản ghi để sửa lỗi chính tả")
    if m.status in MeetingStatus.PROCESSING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cuộc họp đang được xử lý")

    members = db.scalars(select(WorkspaceMember).where(WorkspaceMember.workspace_id == m.workspace_id)).all()
    member_names: list[str] = []
    for wm in members:
        if wm.user and wm.user.full_name:
            member_names.append(wm.user.full_name)
        member_names.extend(wm.nicknames or [])
    for t in m.tracks:
        if t.speaker_name:
            member_names.append(t.speaker_name)

    orig_segments = deepcopy(m.transcript.segments)
    orig_transcript_id = m.transcript.id
    orig_updated_at = m.transcript.updated_at
    # Đóng transaction đọc trước khi gọi Gemini (có thể kéo dài 30–120s) để không giữ kết nối/lock DB
    db.rollback()

    try:
        new_segments = polish_transcript_segments(orig_segments, member_names)
    except LLMError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e

    # Khóa cuộc họp và kiểm tra lại quyền + trạng thái / phiên bản bản ghi để không ghi đè chỉnh sửa song song
    m = _get_meeting(db, meeting_id, user, for_update=True)
    review_service.require_reviewer(db, m, user)
    if m.status in MeetingStatus.PROCESSING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cuộc họp đang được xử lý")
    db.expire(m, ["transcript"])
    tr = m.transcript
    if tr is None or tr.id != orig_transcript_id or tr.updated_at != orig_updated_at:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Bản ghi đã thay đổi trong lúc AI sửa chính tả, hãy thử lại",
        )

    has_speaker = m.source_type == "online" or any(s.get("speaker") for s in new_segments)
    tr.segments = new_segments
    tr.full_text = (
        speaker_merge.full_text(new_segments)
        if has_speaker
        else ("\n" if m.source_type == "text" else " ").join(s["text"] for s in new_segments)
    )
    tr.edited = True
    flag_modified(tr, "segments")
    db.commit()
    db.refresh(m)
    svc.notify_meeting(m)
    return _detail(m, db, user)


@router.post("/meetings/{meeting_id}/summarize", response_model=MeetingDetail)
def summarize_meeting(meeting_id: int, user: CurrentUser, db: DB):
    """F13–F16: nhờ AI tóm tắt cuộc họp và tách đầu việc (Ai làm – Làm gì – Hạn chót).

    Chỉ đưa việc vào hàng đợi rồi trả về NGAY (status = summarizing); worker gọi LLM ở
    tiến trình riêng. Gọi lại lần nữa = tóm tắt lại, kết quả cũ bị thay thế.
    """
    m = _get_meeting(db, meeting_id, user, for_update=True)
    review_service.require_reviewer(db, m, user)
    if m.status in MeetingStatus.PROCESSING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cuộc họp đang được xử lý")
    if m.transcript is None or not m.transcript.segments:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cuộc họp chưa có bản ghi để tóm tắt")
    svc.enqueue_summarization(m)
    if db.in_transaction() or db.new or db.dirty or db.deleted:
        db.commit()
    db.expire_all()
    m = db.get(Meeting, meeting_id)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy cuộc họp")
    svc.notify_meeting(m)
    return _detail(m, db, user)


@router.post("/meetings/{meeting_id}/tracks/{track_id}/merge", response_model=MeetingDetail)
def merge_late_track(meeting_id: int, track_id: int, user: CurrentUser, db: DB):
    """Online Meeting: ghi âm của một người về muộn, mà bản ghi đã bị sửa tay hoặc đã tóm tắt nên
    hệ thống không tự ghi đè. Người duyệt bấm "Bổ sung" → lời của người đó được đưa vào bản ghi
    (câu của người khác giữ nguyên)."""
    m = _get_meeting(db, meeting_id, user)
    review_service.require_reviewer(db, m, user)
    track = db.get(MeetingTrack, track_id)
    if track is None or track.meeting_id != m.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy ghi âm này")
    if m.status in MeetingStatus.PROCESSING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cuộc họp đang được xử lý")
    # Nút "Thử lại phần của …" (nhận dạng người này bị lỗi) cũng đi đường này: xóa lỗi cũ TRƯỚC khi đưa
    # vào hàng đợi để worker lỗi lần nữa thì ghi được lỗi mới; Redis tắt thì trả lại lỗi cũ.
    prev_error = track.stt_error
    if prev_error:
        track.stt_error = None
        db.commit()
    try:
        svc.enqueue_late_track(track.id, force=True)
    except HTTPException:
        if prev_error:
            track.stt_error = prev_error
            db.commit()
        raise
    return _detail(m, db, user)


# ---------- Giai đoạn 5: duyệt đầu việc nháp và đẩy lên bảng (F17) ----------


@router.patch("/extracted-tasks/{draft_id}", response_model=MeetingDetail)
def update_draft(draft_id: int, data: ExtractedTaskUpdate, user: CurrentUser, db: DB):
    """Người duyệt sửa một đầu việc nháp (tiêu đề, người làm, hạn, ưu tiên, tick)."""
    meeting_id = db.scalar(select(ExtractedTask.meeting_id).where(ExtractedTask.id == draft_id))
    if meeting_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy đầu việc")
    # Khóa Meeting trước rồi mới khóa ExtractedTask (cùng thứ tự khóa với push_to_board / retry / delete)
    m = _get_meeting(db, meeting_id, user, for_update=True)
    review_service.require_reviewer(db, m, user)
    if m.status in MeetingStatus.PROCESSING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cuộc họp đang được xử lý")
    d = db.scalar(
        select(ExtractedTask)
        .where(ExtractedTask.id == draft_id)
        .with_for_update(of=ExtractedTask)
        .execution_options(populate_existing=True)
    )
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy đầu việc")
    if d.status == ExtractedTaskStatus.ACCEPTED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Việc này đã lên bảng — hãy sửa trực tiếp trên bảng")

    changes = data.model_dump(exclude_unset=True)
    if "title" in changes:
        if not changes["title"]:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Tiêu đề không được để trống")
        d.title = changes["title"]
    name_before = d.assignee_name
    if "assignee_id" in changes or "assignee_name" in changes:
        new_id, new_name = d.assignee_id, d.assignee_name
        if "assignee_id" in changes and changes["assignee_id"] is not None:
            ensure_member_user(db, m.workspace_id, changes["assignee_id"])
            new_id = changes["assignee_id"]
            new_name = None  # đã chọn tài khoản thì bỏ tên chữ
            d.assignee_match = "manual"
        else:
            if "assignee_id" in changes:
                new_id = None
            if "assignee_name" in changes:
                cleaned_name = changes["assignee_name"] or None
                new_name = cleaned_name
                if cleaned_name is not None:
                    new_id = None  # đã nhập tên chữ thì bỏ tài khoản
            if new_id != d.assignee_id or new_name != d.assignee_name:
                d.assignee_match = "manual"
        d.assignee_id, d.assignee_name = new_id, new_name
    if "due_date" in changes:
        d.due_date = changes["due_date"]
        d.due_approximate = False  # người duyệt đã chọn ngày → không còn là ước lượng
    if changes.get("priority"):
        d.priority = changes["priority"]
    if "selected" in changes and changes["selected"] is not None:
        d.selected = changes["selected"]
        if d.selected and d.status == ExtractedTaskStatus.REJECTED:
            d.status = ExtractedTaskStatus.PENDING  # tick lại việc đã bỏ
    db.commit()
    db.refresh(d)  # nạp lại quan hệ `assignee` sau khi đổi người làm
    db.refresh(m)
    if d.assignee_name != name_before:
        publish_event(workspace_room(m.workspace_id), {"type": "names_updated"})
    return _detail(m, db, user)


@router.post("/meetings/{meeting_id}/push", response_model=MeetingDetail)
def push_to_board(meeting_id: int, data: PushIn, user: CurrentUser, db: DB, background: BackgroundTasks):
    """F17: "Đẩy lên bảng" — các việc đang tick thành thẻ thật, trong MỘT transaction."""
    m = _get_meeting(db, meeting_id, user, for_update=True)
    review_service.require_reviewer(db, m, user)
    board = get_board_for_member(db, data.board_id, user)
    created = review_service.push_to_board(db, m, board, user)
    db.commit()
    db.refresh(m)
    board_changed(background, board.id, user.id)
    # F23: mỗi người được giao nhận 1 email liệt kê việc của mình (gửi ở hậu trường, sau khi đã lưu)
    emails = notification_service.meeting_assignment_emails(db, m, board, created, user)
    if emails:
        background.add_task(email_service.send_all, emails)
    svc.notify_meeting(m)
    if any(t.assignee_name for t in created):  # có tên mới chờ người nhận (F21)
        publish_event(workspace_room(m.workspace_id), {"type": "names_updated"})
    return _detail(m, db, user)


AUDIO_TICKET_TTL = timedelta(hours=12)  # đủ cho một buổi nghe lại dài; quá hạn thì tải lại trang


@router.get("/meetings/{meeting_id}/audio-ticket", response_model=AudioTicketOut)
def get_audio_ticket(meeting_id: int, user: CurrentUser, db: DB):
    """Cấp "vé" nghe lại ghi âm (gọi bằng header Authorization như mọi API khác).

    Vé chỉ mở được file ghi âm của ĐÚNG cuộc họp này, hết hạn sau 12 giờ. Trình duyệt đặt vé
    vào link của thẻ <audio> thay cho token đăng nhập.
    """
    m = _get_meeting(db, meeting_id, user)
    ticket = create_scoped_token(user.id, "audio", AUDIO_TICKET_TTL, mid=m.id)
    return AudioTicketOut(url=f"/api/meetings/{m.id}/audio?ticket={ticket}")


@router.get("/meetings/{meeting_id}/audio")
def get_audio(meeting_id: int, ticket: str):
    """Phát lại file ghi âm.

    Thẻ <audio> của trình duyệt không gửi được header Authorization → nhận "vé nghe ghi âm"
    (xem get_audio_ticket) qua query string. KHÔNG nhận token đăng nhập ở đây.
    FileResponse hỗ trợ "Range request" nên tua được tới giữa file.
    """
    claims = decode_scoped_token(ticket, "audio")
    if claims is None or claims.get("mid") != meeting_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Vé nghe ghi âm không hợp lệ hoặc đã hết hạn")
    user_id = claims["sub"]
    with SessionLocal() as db:
        m = db.get(Meeting, meeting_id)
        # Vẫn kiểm tra tư cách thành viên: người đã bị mời ra khỏi nhóm thì vé cũ hết tác dụng
        if m is None or db.get(WorkspaceMember, (m.workspace_id, user_id)) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy cuộc họp")
        path = svc.audio_abspath(m)
        if path is None or not path.exists():
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có file ghi âm")
        return FileResponse(
            path,
            media_type=svc.audio_media_type(m),
            filename=m.audio_filename,
            content_disposition_type="inline",
            # "nosniff": cấm trình duyệt tự đoán loại file từ nội dung → file ghi âm luôn được
            # coi là âm thanh, không bao giờ bị chạy như trang web
            headers={"X-Content-Type-Options": "nosniff"},
        )
