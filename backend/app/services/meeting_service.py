"""Nghiệp vụ cuộc họp: lưu file ghi âm, đưa vào hàng đợi, báo tiến độ."""

from collections.abc import Callable
from copy import deepcopy
from datetime import date
import logging
import shutil
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError

from app.ai.audio_safe import is_playlist_file, is_playlist_payload, safe_open_audio
from app.core.config import get_settings
from app.core.realtime import publish_event, workspace_room
from app.models import (
    ExtractedTask,
    ExtractedTaskStatus,
    Meeting,
    MeetingStatus,
    MeetingSummary,
    MeetingTrack,
    Transcript,
)

log = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parents[2]
MAX_UPLOAD_BYTES = 300 * 1024 * 1024  # 300MB ≈ 5 giờ ghi âm mp3
# Đuôi file → loại file (MIME) khi phát lại. Server TỰ quyết định loại file theo đuôi, KHÔNG tin
# loại file do trình duyệt khai báo lúc tải lên: kẻ xấu có thể gửi file "x.mp3" nhưng khai là trang
# web (text/html) chứa mã độc → đồng đội mở link nghe lại là mã chạy trên trang MeetFlow (lỗi XSS).
AUDIO_MIME = {
    ".mp3": "audio/mpeg",
    ".mpeg": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".wav": "audio/wav",
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".amr": "audio/amr",
    ".wma": "audio/x-ms-wma",
}
AUDIO_EXTS = set(AUDIO_MIME)
TEXT_EXTS = {".txt"}
CHUNK = 1024 * 1024


def upload_root() -> Path:
    p = Path(get_settings().UPLOAD_DIR)
    if not p.is_absolute():
        p = BACKEND_ROOT / p
    p.mkdir(parents=True, exist_ok=True)
    return p


def file_ext(filename: str | None) -> str:
    return Path(filename or "").suffix.lower()


def save_audio(file: UploadFile, meeting: Meeting) -> None:
    """Ghi file xuống đĩa theo từng khối 1MB (không đọc cả file vào RAM).

    Lưu tách theo thư mục nhóm (`uploads/meetings/{workspace_id}/{meeting.id}{ext}`) để cô lập
    giữa các nhóm (S1) và từ chối ngay payload playlist/manifest (`ffconcat`, `#EXTM3U`, `<MPD`…).
    """
    ext = file_ext(file.filename)
    folder = upload_root() / "meetings" / str(meeting.workspace_id)
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{meeting.id}{ext}"
    size = 0
    head = bytearray()
    try:
        with dest.open("wb") as out:
            while chunk := file.file.read(CHUNK):
                if len(head) < 4096:
                    head.extend(chunk[: 4096 - len(head)])
                    if is_playlist_payload(bytes(head)):
                        raise HTTPException(
                            status.HTTP_400_BAD_REQUEST,
                            "File ghi âm không hợp lệ (không hỗ trợ file danh sách phát/playlist)",
                        )
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "File quá lớn (tối đa 300MB)")
                out.write(chunk)
        if size == 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "File rỗng")
        if is_playlist_file(dest):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "File ghi âm không hợp lệ (không hỗ trợ file danh sách phát/playlist)",
            )
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    meeting.audio_path = str(dest.relative_to(upload_root()))
    meeting.audio_filename = (file.filename or dest.name)[:255]
    meeting.audio_size = size
    meeting.audio_mime = AUDIO_MIME[ext]  # không lưu file.content_type do trình duyệt khai báo


def audio_abspath(meeting: Meeting) -> Path | None:
    """Giải đường dẫn tuyệt đối an toàn bên trong `uploads/` (tương thích cả cấu trúc cũ và mới theo nhóm)."""
    if not meeting.audio_path:
        return None
    root = upload_root().resolve()
    candidate = (root / meeting.audio_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        log.warning("Từ chối audio_path ngoài thư mục uploads cho cuộc họp %s: %r", meeting.id, meeting.audio_path)
        return None
    return candidate


def audio_media_type(meeting: Meeting) -> str:
    """Loại file khi phát lại, suy ra từ đuôi file trên đĩa (do server đặt: "<id><đuôi>").

    Không dùng cột audio_mime → cả những cuộc họp tải lên TRƯỚC bản sửa này (có thể đã lưu
    loại file giả) cũng được phát an toàn. Đuôi lạ → "application/octet-stream" (trình duyệt
    chỉ tải về, không mở ra như trang web).
    """
    ext = Path(meeting.audio_path or "").suffix.lower()
    return AUDIO_MIME.get(ext, "application/octet-stream")


def collect_audio_targets(
    meeting: Meeting,
    *,
    tracks: list[MeetingTrack] | None = None,
    room_ids: set[int] | None = None,
) -> tuple[Path | None, list[Path]]:
    """Thu thập danh sách file ghi âm + thư mục track TRƯỚC khi xóa bản ghi CSDL (L2)."""
    rids = set(room_ids or ())
    track_list = tracks if tracks is not None else list(meeting.tracks)
    rids.update(t.room_id for t in track_list if t.room_id is not None)
    root = upload_root().resolve()
    room_dirs = [root / "rooms" / str(rid) for rid in sorted(rids)]
    return audio_abspath(meeting), room_dirs


def remove_audio_targets(audio_file: Path | None, room_dirs: list[Path]) -> None:
    """Xóa file ghi âm + thư mục track trên đĩa (chỉ gọi SAU khi `db.commit()` thành công)."""
    for room_dir in room_dirs:
        shutil.rmtree(room_dir, ignore_errors=True)
    if audio_file is not None:
        try:
            audio_file.unlink(missing_ok=True)
        except OSError as e:  # file đang bị worker mở (Windows khóa file) → bỏ qua
            log.warning("Không xóa được %s: %s", audio_file, e)


def delete_audio(meeting: Meeting) -> None:
    audio_file, room_dirs = collect_audio_targets(meeting)
    remove_audio_targets(audio_file, room_dirs)


def fix_webm_duration(path: Path) -> bool:
    """Ghi âm từ trình duyệt (MediaRecorder) ra file .webm KHÔNG có thông tin thời lượng
    (vì trình duyệt ghi theo luồng, không biết trước khi nào dừng) → thẻ <audio> hiện
    độ dài "vô cực" và không tua được.

    Cách sửa: "remux" — đọc từng gói dữ liệu rồi ghi sang file mới (KHÔNG mã hóa lại,
    chất lượng giữ nguyên, rất nhanh). Bộ ghi webm sẽ tự điền thời lượng + bảng mục lục
    (cues) để tua. Lỗi thì giữ nguyên file cũ (vẫn chuyển giọng nói được bình thường).
    """
    if path.suffix.lower() != ".webm":
        return False
    import av

    tmp = path.with_suffix(".remux.webm")
    try:
        with (
            safe_open_audio(path, allowed_formats=frozenset({"matroska"})) as src,
            av.open(str(tmp), "w", format="webm") as dst,
        ):
            in_stream = next(s for s in src.streams if s.type == "audio")
            out_stream = dst.add_stream_from_template(in_stream)
            for packet in src.demux(in_stream):
                if packet.dts is None:  # gói rỗng cuối luồng
                    continue
                packet.stream = out_stream
                dst.mux(packet)
        tmp.replace(path)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("Không remux được %s: %s", path, e)
        tmp.unlink(missing_ok=True)
        return False


def text_to_segments(text: str) -> list[dict]:
    """Văn bản dán vào → mỗi dòng không rỗng là 1 đoạn (không có mốc thời gian)."""
    return [{"start": None, "end": None, "text": line.strip()} for line in text.splitlines() if line.strip()]


def set_transcript_from_text(db: Session, meeting: Meeting, text: str) -> None:
    segments = text_to_segments(text)
    if not segments:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nội dung văn bản trống")
    tr = meeting.transcript or Transcript(meeting_id=meeting.id)
    tr.segments = segments
    tr.full_text = "\n".join(s["text"] for s in segments)
    tr.language = "vi"
    tr.stt_model = "manual-text"
    db.add(tr)
    meeting.status = MeetingStatus.TRANSCRIBED
    meeting.progress = 100


def reschedule_draft_dues(meeting: Meeting, old_date: date, new_date: date) -> None:
    """Đổi ngày họp → tính lại hạn chót của các đầu việc CHƯA đẩy lên bảng (quyết định 02/12).

    Hạn chót được tính từ câu gốc ("thứ Sáu tuần sau") theo ngày họp. Chỉ tính lại khi hạn hiện tại vẫn là
    hạn hệ thống tự tính theo ngày CŨ — người duyệt đã tự chọn ngày khác thì giữ nguyên. Việc đã lên bảng
    (accepted) không đổi: thẻ trên bảng có thể đã được sửa.
    """
    from app.ai.postprocess.vi_date_parser import parse_due

    for d in meeting.extracted_tasks:
        if d.status == ExtractedTaskStatus.ACCEPTED or not d.due_text:
            continue
        if d.due_date != parse_due(d.due_text, old_date).date:
            continue  # người duyệt đã tự chọn hạn khác → không đè
        due = parse_due(d.due_text, new_date)
        d.due_date, d.due_approximate = due.date, due.approximate


def notify_meeting(meeting: Meeting) -> None:
    """Báo cho mọi người đang mở trang nhóm / trang cuộc họp."""
    publish_event(
        workspace_room(meeting.workspace_id),
        {
            "type": "meeting_updated",
            "meeting_id": meeting.id,
            "status": meeting.status,
            "progress": meeting.progress,
            "status_note": meeting.status_note,
        },
    )


REDIS_ENQUEUE_ERROR = "Không kết nối được hàng đợi (Redis). Hãy bật Docker rồi bấm Thử lại."


def _lock_meeting_if_same_job(db: Session, meeting_id: int, expected_job_id: str) -> Meeting | None:
    """Khóa lại dòng `Meeting` bằng `FOR UPDATE OF meetings` sau lỗi Redis.

    Trả `None` nếu cuộc họp đã bị xóa song song hoặc đã bị job khác thay thế (không ghi đè, không 500).
    """
    try:
        locked = db.scalar(
            select(Meeting)
            .where(Meeting.id == meeting_id)
            .with_for_update(of=Meeting)
            .execution_options(populate_existing=True)
        )
    except (StaleDataError, ObjectDeletedError):
        db.rollback()
        return None
    if locked is None or locked.job_id != expected_job_id:
        db.rollback()
        return None
    return locked


def enqueue_transcription(
    meeting: Meeting,
    *,
    on_redis_error: Callable[[Session, Meeting], None] | None = None,
) -> None:
    """Đưa cuộc họp vào hàng đợi Redis để worker chuyển giọng nói thành văn bản.

    API trả kết quả NGAY, không chờ. Worker xử lý ở tiến trình riêng.
    PHẢI commit trạng thái `queued` xuống CSDL TRƯỚC khi đẩy job lên Redis để worker chạy
    nhanh không bao giờ bị commit sau đó của API ghi đè ngược về `queued`.
    """
    from app.core.queue import meeting_queue

    db = object_session(meeting)
    meeting_id = meeting.id
    source_type = meeting.source_type
    job_id = uuid.uuid4().hex
    meeting.job_id = job_id
    meeting.status = MeetingStatus.QUEUED
    meeting.progress = 0
    meeting.error = None
    meeting.status_note = None
    if db is not None:
        db.commit()

    try:
        meeting_queue.enqueue(
            # Online Meeting: nhận dạng từng người một rồi ghép lại (có tên người nói)
            "app.workers.online_jobs.process_online_meeting_job"
            if source_type == "online"
            else "app.workers.jobs.process_meeting_job",
            meeting_id,
            job_id=job_id,
            job_timeout=2 * 60 * 60,  # tối đa 2 giờ / file
            result_ttl=24 * 60 * 60,
            failure_ttl=7 * 24 * 60 * 60,
        )
    except Exception as e:  # noqa: BLE001 — Redis chưa chạy
        log.error("Không đưa được vào hàng đợi: %s", e)
        if db is not None:
            db.rollback()
            locked = _lock_meeting_if_same_job(db, meeting_id, job_id)
            if on_redis_error is not None:
                if locked is not None:
                    on_redis_error(db, locked)
                    try:
                        db.commit()
                    except (StaleDataError, ObjectDeletedError):
                        db.rollback()
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    "Không kết nối được hàng đợi (Redis). Hãy bật Docker rồi thử lại.",
                ) from e
            if locked is not None:
                locked.job_id = None
                locked.status = MeetingStatus.FAILED
                locked.error = REDIS_ENQUEUE_ERROR
                try:
                    db.commit()
                except (StaleDataError, ObjectDeletedError):
                    db.rollback()
        else:
            meeting.job_id = None
            meeting.status = MeetingStatus.FAILED
            meeting.error = REDIS_ENQUEUE_ERROR
            if on_redis_error is not None:
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    "Không kết nối được hàng đợi (Redis). Hãy bật Docker rồi thử lại.",
                ) from e


def enqueue_late_track(track_id: int, force: bool = False) -> None:
    """Online Meeting: ghi âm của một người về SAU khi cuộc họp đã được nhận dạng → nhận dạng bổ sung.

    `force=True`: người duyệt đã bấm "Bổ sung" → đưa vào bản ghi dù bản ghi đã sửa tay / đã tóm tắt.
    """
    from app.core.queue import meeting_queue

    try:
        meeting_queue.enqueue(
            "app.workers.online_jobs.process_late_track_job",
            track_id,
            force,
            job_timeout=2 * 60 * 60,
            result_ttl=24 * 60 * 60,
            failure_ttl=7 * 24 * 60 * 60,
        )
    except Exception as e:  # noqa: BLE001 — Redis chưa chạy
        log.error("Không đưa được ghi âm đến muộn vào hàng đợi: %s", e)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Không kết nối được hàng đợi (Redis). Hãy bật Docker rồi thử lại."
        ) from e


def enqueue_summarization(meeting: Meeting) -> None:
    """Đưa cuộc họp vào hàng đợi để worker gọi LLM tóm tắt + trích xuất đầu việc (Giai đoạn 4).

    Dùng chung hàng đợi với bước chuyển giọng nói → worker vẫn xử lý lần lượt từng việc.
    PHẢI commit trạng thái `summarizing` xuống CSDL TRƯỚC khi đẩy job lên Redis.
    """
    from app.core.queue import meeting_queue

    db = object_session(meeting)
    meeting_id = meeting.id
    prev = (meeting.status, meeting.progress, meeting.error, meeting.status_note, meeting.job_id)
    job_id = uuid.uuid4().hex
    meeting.job_id = job_id
    meeting.status = MeetingStatus.SUMMARIZING
    meeting.progress = 0
    meeting.error = None
    meeting.status_note = None
    if db is not None:
        db.commit()

    try:
        meeting_queue.enqueue(
            "app.workers.jobs.summarize_meeting_job",
            meeting_id,
            job_id=job_id,
            job_timeout=30 * 60,
            result_ttl=24 * 60 * 60,
            failure_ttl=7 * 24 * 60 * 60,
        )
    except Exception as e:  # noqa: BLE001 — Redis chưa chạy
        log.error("Không đưa được vào hàng đợi: %s", e)
        if db is not None:
            db.rollback()
            locked = _lock_meeting_if_same_job(db, meeting_id, job_id)
            if locked is not None:
                locked.status, locked.progress, locked.error, locked.status_note, locked.job_id = prev
                try:
                    db.commit()
                except (StaleDataError, ObjectDeletedError):
                    db.rollback()
        else:
            meeting.status, meeting.progress, meeting.error, meeting.status_note, meeting.job_id = prev
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Không kết nối được hàng đợi (Redis). Hãy bật Docker rồi thử lại."
        ) from e


def snapshot_ai_results(db: Session, meeting: Meeting) -> tuple[dict | None, list[dict]]:
    """Chụp nhanh biên bản & các đầu việc nháp chưa đẩy trước khi `clear_ai_results` (L1).

    Dùng để khôi phục nguyên vẹn trong transaction đã khóa nếu đẩy job sang Redis thất bại.
    """
    sm = db.scalar(select(MeetingSummary).where(MeetingSummary.meeting_id == meeting.id))
    summary_snap: dict | None = None
    if sm is not None:
        summary_snap = {
            "summary": deepcopy(sm.summary),
            "llm_model": sm.llm_model,
            "fallback_from": sm.fallback_from,
            "chunk_count": sm.chunk_count,
            "processing_sec": sm.processing_sec,
            "input_tokens": sm.input_tokens,
            "output_tokens": sm.output_tokens,
            "created_at": sm.created_at,
        }

    drafts = db.scalars(
        select(ExtractedTask)
        .where(ExtractedTask.meeting_id == meeting.id, ExtractedTask.status != ExtractedTaskStatus.ACCEPTED)
        .order_by(ExtractedTask.position, ExtractedTask.id)
    ).all()
    drafts_snap: list[dict] = [
        {
            "position": d.position,
            "title": d.title,
            "raw_assignee": d.raw_assignee,
            "assignee_id": d.assignee_id,
            "assignee_match": d.assignee_match,
            "assignee_score": d.assignee_score,
            "assignee_candidates": deepcopy(d.assignee_candidates),
            "assignee_name": d.assignee_name,
            "due_text": d.due_text,
            "due_date": d.due_date,
            "due_approximate": d.due_approximate,
            "priority": d.priority,
            "evidence_quote": d.evidence_quote,
            "evidence_found": d.evidence_found,
            "evidence_segment": d.evidence_segment,
            "evidence_start": d.evidence_start,
            "status": d.status,
            "selected": d.selected,
            "task_id": d.task_id,
            "duplicate_of_task_id": d.duplicate_of_task_id,
            "created_at": d.created_at,
        }
        for d in drafts
    ]
    return summary_snap, drafts_snap


def restore_ai_results(db: Session, meeting: Meeting, snapshot: tuple[dict | None, list[dict]]) -> None:
    """Khôi phục biên bản & đầu việc nháp sau khi đẩy Redis thất bại (gọi bên trong lock Meeting)."""
    summary_snap, drafts_snap = snapshot
    if summary_snap is not None:
        existing_sm = db.scalar(select(MeetingSummary).where(MeetingSummary.meeting_id == meeting.id))
        if existing_sm is None:
            db.add(MeetingSummary(meeting_id=meeting.id, **summary_snap))
    for d_data in drafts_snap:
        db.add(ExtractedTask(meeting_id=meeting.id, **d_data))
    db.flush()
    db.expire(meeting, ["summary", "extracted_tasks"])


def clear_ai_results(db: Session, meeting: Meeting) -> None:
    """Xóa biên bản + đầu việc nháp (khi nhận dạng lại giọng nói → bản ghi cũ không còn đúng).

    Đầu việc ĐÃ ĐẨY lên bảng được giữ lại: thẻ trên bảng vẫn còn, cần truy vết được nguồn gốc (F18).
    """
    db.query(ExtractedTask).filter(
        ExtractedTask.meeting_id == meeting.id, ExtractedTask.status != ExtractedTaskStatus.ACCEPTED
    ).delete()
    db.query(MeetingSummary).filter(MeetingSummary.meeting_id == meeting.id).delete()
    db.expire(meeting, ["summary", "extracted_tasks"])
