"""Job của worker cho Online Meeting (Giai đoạn 6): nhận dạng ghi âm riêng của TỪNG NGƯỜI rồi
ghép thành một bản ghi có tên người nói.

    track của Nam ──► Whisper ──► các câu của Nam (dời mốc thời gian) ─┐
    track của Lan ──► Whisper ──► các câu của Lan (dời mốc thời gian) ─┼─► trộn theo thời gian
    track của Minh ─► Whisper ──► các câu của Minh ────────────────────┘    + lọc tiếng vọng
                                                                              │
                                              bản ghi "Nam: … / Lan: … / Minh: …" ──► pipeline GĐ4

GPU 4GB chỉ chạy được một việc mỗi lúc → các track được nhận dạng LẦN LƯỢT.
"""

import logging
import time

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError

from app.ai import audio_mix
from app.ai.audio_safe import UnsafeAudioError, is_playlist_file
from app.ai.postprocess import speaker_merge
from app.ai.stt import get_stt_provider
from app.ai.stt.fallback import merge_model_labels
from app.core.database import SessionLocal
from app.models import Meeting, MeetingRoom, MeetingStatus, MeetingTrack, Transcript
from app.services.meeting_service import notify_meeting, upload_root
from app.services.room_service import track_abspath
from app.workers.jobs import build_initial_prompt, build_stt_hints, stt_supports_hotwords

log = logging.getLogger(__name__)


def _room_of(db, meeting: Meeting) -> MeetingRoom | None:
    return db.scalar(select(MeetingRoom).where(MeetingRoom.meeting_id == meeting.id))


def track_offset(track: MeetingTrack, room: MeetingRoom) -> float:
    """Track này bắt đầu sau lúc chủ phòng bấm "Bắt đầu ghi" bao nhiêu giây (người vào muộn > 0)."""
    if room.recording_started_at is None:
        return 0.0
    return max(0.0, (track.started_at - room.recording_started_at).total_seconds())


def _stt_error_text(e: Exception) -> str:
    """Câu lỗi nhận dạng lưu vào `track.stt_error` và hiện ở trang cuộc họp."""
    return f"{type(e).__name__}: {str(e)[:200]}"


def _invoke_stt(stt, audio_path: str, on_progress, prompt: str | None, hotwords: str | None):
    """Gọi `stt.transcribe` kèm `hotwords` nếu provider hỗ trợ (tương thích `FakeSTT` trong unit test)."""
    if stt_supports_hotwords(stt):
        try:
            return stt.transcribe(
                audio_path,
                language="vi",
                on_progress=on_progress,
                initial_prompt=prompt,
                hotwords=hotwords,
            )
        except TypeError as exc:
            if "hotwords" not in str(exc):
                raise
    return stt.transcribe(audio_path, language="vi", on_progress=on_progress, initial_prompt=prompt)


def transcribe_track(
    stt,
    track: MeetingTrack,
    room: MeetingRoom,
    prompt: str | None,
    on_progress=None,
    hotwords: str | None = None,
) -> str | None:
    """Nhận dạng ghi âm của MỘT người → lưu các câu (đã dời lên trục thời gian chung, kèm âm lượng)
    vào `track.segments`. Trả về tên mô hình STT đã dùng.

    Nếu file bị cụt đuôi (đóng tab đột ngột) hoặc container `.m4a` (Safari/iOS) lỗi phần cuối khiến
    STT lỗi trực tiếp → tự cứu phần âm thanh hợp lệ sang `.wav` tạm rồi nhận dạng lại.
    """
    path = track_abspath(track)
    size_before = track.size  # trong lúc nhận dạng có thể vẫn còn khúc về thêm (người rớt mạng)
    if path is None or not path.exists() or size_before == 0:
        track.segments, track.transcribed_size, track.stt_error = [], size_before, None
        return None
    if is_playlist_file(path):
        raise UnsafeAudioError("Từ chối file danh sách phát/manifest không hợp lệ")
    try:
        result = _invoke_stt(stt, str(path), on_progress, prompt, hotwords)
    except UnsafeAudioError:
        raise
    except Exception:
        recovered = path.with_suffix(".recovered.wav")
        try:
            if not audio_mix.transcode_safe_wav(path, recovered):
                raise
            log.info("Track %s (%s): đã cứu âm thanh sang WAV tạm để nhận dạng lại", track.id, track.speaker_name)
            result = _invoke_stt(stt, str(recovered), on_progress, prompt, hotwords)
        finally:
            recovered.unlink(missing_ok=True)
    rms_values = audio_mix.segments_rms(path, [(s.start, s.end) for s in result.segments])
    raw = [
        {"start": s.start, "end": s.end, "text": s.text, "rms": rms}
        for s, rms in zip(result.segments, rms_values, strict=True)
    ]
    track.segments = speaker_merge.place_segments(
        raw, track_offset(track, room), track.user_id, track.speaker_name, track.id
    )
    track.transcribed_size = size_before
    track.duration_sec = result.duration_sec
    track.stt_error = None  # nhận dạng được → bỏ lỗi của lần trước (nếu có)
    return result.model


def write_mix(m: Meeting, tracks: list[MeetingTrack], room: MeetingRoom) -> float:
    """Trộn ghi âm của mọi người theo luồng (RAM O(1)) thành MỘT file để nghe lại ở trang cuộc họp."""
    sources = [
        (p, track_offset(t, room))
        for t in tracks
        if t.size > 0 and (p := track_abspath(t)) is not None and p.exists()
    ]
    if not sources:
        return 0.0
    folder = upload_root() / "meetings" / str(m.workspace_id)
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{m.id}.webm"
    ok, duration = audio_mix.mix_files(sources, dest)
    if ok:
        m.audio_path = str(dest.relative_to(upload_root()))
        m.audio_filename = f"online-meeting-{m.id}.webm"
        m.audio_size = dest.stat().st_size
        m.audio_mime = "audio/webm"
        return duration
    return 0.0


def save_transcript(db, m: Meeting, segments: list[dict], model: str | None, duration: float, took: float) -> Transcript:
    tr = m.transcript or Transcript(meeting_id=m.id)
    tr.segments = segments
    tr.full_text = speaker_merge.full_text(segments)
    tr.language = "vi"
    tr.stt_model = model or tr.stt_model
    max_end = max((float(s["end"]) for s in segments if s.get("end") is not None), default=0.0)
    tr.duration_sec = round(max(float(duration or 0.0), max_end), 2)
    tr.processing_sec = round(took, 2)
    db.add(tr)
    return tr


def _delete_mixed_audio(meeting_id: int, workspace_id: int | None = None) -> None:
    """Dọn file `.webm` vừa trộn nếu cuộc họp đã bị xóa trong lúc `write_mix` đang chạy (#14)."""
    if workspace_id is not None:
        (upload_root() / "meetings" / str(workspace_id) / f"{meeting_id}.webm").unlink(missing_ok=True)
    (upload_root() / "meetings" / f"{meeting_id}.webm").unlink(missing_ok=True)


def _fail(db, m: Meeting, message: str) -> dict:
    m.status, m.error, m.status_note = MeetingStatus.FAILED, message, None
    try:
        db.commit()
    except (StaleDataError, ObjectDeletedError):
        db.rollback()
        return {"skipped": "deleted"}
    notify_meeting(m)
    return {"error": message}


def process_online_meeting_job(meeting_id: int) -> dict:
    """Cuộc họp Online Meeting: nhận dạng từng người, ghép bản ghi có TÊN NGƯỜI NÓI, lọc tiếng
    vọng, trộn một file nghe lại."""
    t0 = time.perf_counter()
    with SessionLocal() as db:
        m = db.get(Meeting, meeting_id)
        if m is None:  # cuộc họp đã bị xóa trong lúc chờ
            return {"skipped": True}
        workspace_id = m.workspace_id
        room = _room_of(db, m)
        initial_tracks = [t for t in (room.tracks if room else []) if t.size > 0]
        if room is None or not initial_tracks:
            return _fail(db, m, "Không tìm thấy ghi âm của cuộc họp trên máy chủ")

        # Chụp danh sách track ID ngay từ đầu job (L3): các track ban đầu `size == 0` mà nhận
        # thêm dữ liệu giữa chừng sẽ KHÔNG bị đánh dấu `merged = True` hay trộn nhầm khi chưa STT.
        attempted_ids: list[int] = [t.id for t in initial_tracks]
        total_tracks = len(attempted_ids)

        m.status, m.progress, m.error, m.status_note = MeetingStatus.TRANSCRIBING, 0, None, None
        try:
            db.commit()
        except (StaleDataError, ObjectDeletedError):
            db.rollback()
            return {"skipped": "deleted"}
        notify_meeting(m)

        # Báo tiến độ: tối đa ~1 lần/giây và chỉ khi tăng ≥ 1%
        last = {"pct": 0, "t": 0.0}
        deleted = {"flag": False}

        def progress_for(i: int):
            def on_progress(p: float) -> None:
                if deleted["flag"]:
                    return
                pct = min(95, int((i + p) / total_tracks * 95))
                now = time.monotonic()
                if pct > last["pct"] and now - last["t"] >= 1.0:
                    last.update(pct=pct, t=now)
                    try:
                        m.progress = pct
                        db.commit()
                    except (StaleDataError, ObjectDeletedError):
                        db.rollback()
                        deleted["flag"] = True
                        return
                    notify_meeting(m)

            return on_progress

        try:
            stt = get_stt_provider()
        except Exception as e:  # noqa: BLE001 — không nạp được mô hình (hết VRAM...)
            log.exception("Không nạp được mô hình STT cho cuộc họp %s", meeting_id)
            return _fail(db, m, f"Lỗi xử lý ghi âm: {type(e).__name__}: {str(e)[:300]}")

        if stt_supports_hotwords(stt):
            prompt, hotwords = build_stt_hints(db, workspace_id)
        else:
            prompt, hotwords = build_initial_prompt(db, workspace_id), None

        errors: list[str] = []
        transcribed_ids: set[int] = set()
        model: str | None = None
        for i, tid in enumerate(attempted_ids):
            if deleted["flag"]:
                return {"skipped": "deleted"}
            # Nạp lại trạng thái track mới nhất từ CSDL (tránh đọc `t.size` cũ do `expire_on_commit=False`)
            t = db.scalar(
                select(MeetingTrack)
                .where(MeetingTrack.id == tid)
                .execution_options(populate_existing=True)
            )
            room = _room_of(db, m)
            if t is None or room is None:
                return {"skipped": "deleted"}
            speaker_name = getattr(t, "speaker_name", f"track-{i}")
            size_before = t.size
            try:
                used = transcribe_track(stt, t, room, prompt, progress_for(i), hotwords=hotwords)
                # Một người phải dùng Whisper dự phòng là cả bản ghi mang nhãn dự phòng (không lấy theo người cuối)
                model = merge_model_labels(model, used)
                if size_before > 0:
                    transcribed_ids.add(tid)
            except (StaleDataError, ObjectDeletedError):
                db.rollback()
                return {"skipped": "deleted"}
            except Exception as e:  # noqa: BLE001 — một file hỏng không được làm hỏng cả cuộc họp
                log.exception("Cuộc họp %s: lỗi nhận dạng ghi âm của %s", meeting_id, speaker_name)
                message = _stt_error_text(e)
                errors.append(f"{speaker_name}: {message}")
                try:
                    t_fresh = db.scalar(
                        select(MeetingTrack)
                        .where(MeetingTrack.id == tid)
                        .execution_options(populate_existing=True)
                    )
                    if t_fresh is None:
                        db.rollback()
                        return {"skipped": "deleted"}
                    t_fresh.segments, t_fresh.transcribed_size = [], t_fresh.size
                    # Ghi lại lỗi để trang cuộc họp cảnh báo "thiếu lời của …" + nút thử lại phần người này
                    t_fresh.stt_error = message
                except (StaleDataError, ObjectDeletedError):
                    db.rollback()
                    return {"skipped": "deleted"}
            try:
                db.commit()
            except (StaleDataError, ObjectDeletedError):
                db.rollback()
                return {"skipped": "deleted"}

        # Kiểm tra cuộc họp còn tồn tại TRƯỚC khi trộn audio `write_mix` (#14)
        db.expire_all()
        m = db.get(Meeting, meeting_id)
        if m is None:
            return {"skipped": "deleted"}
        room = _room_of(db, m)
        transcribed_tracks = (
            db.scalars(
                select(MeetingTrack)
                .where(MeetingTrack.id.in_(transcribed_ids))
                .order_by(MeetingTrack.id)
            ).all()
            if transcribed_ids
            else []
        )
        merged, echoes = speaker_merge.merge_tracks([t.segments for t in transcribed_tracks])
        if echoes:
            log.info("Cuộc họp %s: bỏ %d câu là tiếng vọng: %s", meeting_id, len(echoes), [e["text"] for e in echoes])

        if not merged:
            if attempted_ids and len(errors) == len(attempted_ids):
                return _fail(db, m, "Lỗi xử lý ghi âm: " + "; ".join(errors))
            return _fail(
                db, m, "Không nhận ra lời nói trong ghi âm của buổi họp (không ai nói, hoặc mic của mọi người đều tắt)."
            )

        prev_audio_path = m.audio_path
        mixed_duration = write_mix(m, transcribed_tracks, room) if room else 0.0
        mix_meta = (
            (m.audio_path, m.audio_filename, m.audio_size, m.audio_mime)
            if (mixed_duration > 0 or (m.audio_path and m.audio_path != prev_audio_path))
            else None
        )

        # Kiểm tra lại SAU khi `write_mix` (ffmpeg có thể chạy nhiều giây): nếu cuộc họp đã bị xóa
        # thì xóa ngay file `.webm` vừa tạo để tránh để lại file rác trên đĩa (#14).
        db.rollback()
        db.expire_all()
        m = db.get(Meeting, meeting_id)
        if m is None:
            _delete_mixed_audio(meeting_id, workspace_id)
            return {"skipped": "deleted"}
        if mix_meta is not None:
            m.audio_path, m.audio_filename, m.audio_size, m.audio_mime = mix_meta

        final_tracks = (
            db.scalars(
                select(MeetingTrack)
                .where(MeetingTrack.id.in_(transcribed_ids))
                .order_by(MeetingTrack.id)
            ).all()
            if transcribed_ids
            else []
        )
        tr = save_transcript(db, m, merged, model, mixed_duration, time.perf_counter() - t0)
        tr.edited = False
        for t in final_tracks:
            t.merged = True
        m.status, m.progress = MeetingStatus.TRANSCRIBED, 100
        try:
            db.commit()
        except (StaleDataError, ObjectDeletedError, IntegrityError):
            db.rollback()
            db.expire_all()
            if db.get(Meeting, meeting_id) is None:
                _delete_mixed_audio(meeting_id, workspace_id)
                return {"skipped": "deleted"}
            raise
        notify_meeting(m)
        log.info(
            "Cuộc họp online %s: %d người, %d câu, bỏ %d câu vọng, xử lý %.1fs",
            meeting_id, len(final_tracks), len(merged), len(echoes), time.perf_counter() - t0,
        )
        return {"tracks": len(final_tracks), "segments": len(merged), "echoes": len(echoes), "errors": errors}


def process_late_track_job(track_id: int, force: bool = False) -> dict:
    """Ghi âm của một người về SAU khi cuộc họp đã được nhận dạng (rớt mạng, đóng tab đột ngột).

    - Nhận dạng lại track đó (nếu có phần mới) — kể cả khi cuộc họp đang `summarizing` (#13) để
      ngay khi tóm tắt xong giao diện hiện nút "Bổ sung".
    - Bản ghi chưa bị sửa tay và chưa tóm tắt → TỰ bổ sung lời của người đó vào bản ghi.
    - Ngược lại → để chờ (`merged = False`); người duyệt bấm "Bổ sung" (force=True) mới đưa vào,
      vì tự ghi đè lên bản ghi người ta đã sửa / đã dùng để tóm tắt là không an toàn.
    """
    t0 = time.perf_counter()
    with SessionLocal() as db:
        track = db.get(MeetingTrack, track_id)
        m = db.get(Meeting, track.meeting_id) if track and track.meeting_id else None
        if track is None or m is None:
            return {"skipped": True}
        meeting_id = m.id
        workspace_id = m.workspace_id
        room = track.room
        # #13: chỉ bỏ qua khi job nhận dạng chính chưa xong; KHÔNG bỏ qua khi đang SUMMARIZING
        if m.status in {MeetingStatus.QUEUED, MeetingStatus.TRANSCRIBING}:
            return {"skipped": "meeting is processing"}

        model: str | None = None
        if track.has_new_audio or not track.segments:
            try:
                stt = get_stt_provider()
                if stt_supports_hotwords(stt):
                    prompt, hotwords = build_stt_hints(db, workspace_id)
                else:
                    prompt, hotwords = build_initial_prompt(db, workspace_id), None
                model = transcribe_track(stt, track, room, prompt, hotwords=hotwords)
            except (StaleDataError, ObjectDeletedError):
                db.rollback()
                return {"skipped": "deleted"}
            except Exception as e:  # noqa: BLE001
                log.exception("Lỗi nhận dạng ghi âm đến muộn (track %s)", track_id)
                db.rollback()
                message = _stt_error_text(e)
                # Trước đây chỉ ghi log → không ai biết bản ghi thiếu lời người này. Giờ báo lên trang cuộc họp.
                try:
                    failed = db.get(MeetingTrack, track_id)
                    if failed is not None:
                        failed.stt_error = message
                        db.commit()
                        if (mm := db.get(Meeting, meeting_id)) is not None:
                            notify_meeting(mm)
                except (StaleDataError, ObjectDeletedError):
                    db.rollback()
                return {"error": message}
            track.merged = False
            try:
                db.commit()
            except (StaleDataError, ObjectDeletedError):
                db.rollback()
                return {"skipped": "deleted"}

        # Kiểm tra nhanh trước khi chạy `write_mix` (tránh trộn audio khi đang tóm tắt / đã xóa / chờ duyệt)
        db.expire_all()
        m = db.get(Meeting, meeting_id)
        track = db.get(MeetingTrack, track_id)
        if m is None or track is None:
            return {"skipped": "deleted"}
        if m.status in {MeetingStatus.QUEUED, MeetingStatus.TRANSCRIBING}:
            return {"skipped": "meeting is processing"}
        if m.status == MeetingStatus.SUMMARIZING:
            if track.merged:
                track.merged = False
                try:
                    db.commit()
                except (StaleDataError, ObjectDeletedError):
                    db.rollback()
                    return {"skipped": "deleted"}
            notify_meeting(m)
            return {"pending": True}

        tr = m.transcript
        untouched = tr is None or (not tr.edited and m.summary is None)
        if not (force or untouched):
            notify_meeting(m)  # trang cuộc họp hiện nút "Bổ sung ghi âm của …"
            return {"pending": True}

        preview_merged, _ = speaker_merge.replace_track(list(tr.segments) if tr else [], track.id, track.segments)
        if not preview_merged:
            db.rollback()
            db.expire_all()
            m = db.scalar(select(Meeting).where(Meeting.id == meeting_id).with_for_update(of=Meeting))
            track = db.get(MeetingTrack, track_id)
            if m is None or track is None:
                db.rollback()
                return {"skipped": "deleted"}
            if m.status in {MeetingStatus.QUEUED, MeetingStatus.TRANSCRIBING}:
                db.rollback()
                return {"skipped": "meeting is processing"}
            if m.status == MeetingStatus.SUMMARIZING:
                db.rollback()
                notify_meeting(m)
                return {"pending": True}
            tr_now = m.transcript
            merged_now, _ = speaker_merge.replace_track(list(tr_now.segments) if tr_now else [], track.id, track.segments)
            if not merged_now:
                track.merged = True
                db.commit()
                return {"empty": True}
            db.rollback()
            db.expire_all()
            m = db.get(Meeting, meeting_id)
            track = db.get(MeetingTrack, track_id)
            if m is None or track is None:
                return {"skipped": "deleted"}

        # Trộn lại file nghe lại cho có cả tiếng của người đến muộn (theo luồng, RAM O(1))
        room = track.room
        prev_audio_path = m.audio_path
        mixed_duration = write_mix(m, room.tracks, room) if room else 0.0
        mix_meta = (
            (m.audio_path, m.audio_filename, m.audio_size, m.audio_mime)
            if (mixed_duration > 0 or (m.audio_path and m.audio_path != prev_audio_path))
            else None
        )

        # #14 & #15: khóa dòng `Meeting` + nạp mới bản ghi sau `transcribe_track`/`write_mix` để
        # không ghi đè chỉnh sửa tay / AI polish song song, và xóa file rác nếu cuộc họp đã bị xóa.
        db.rollback()
        db.expire_all()
        m = db.scalar(select(Meeting).where(Meeting.id == meeting_id).with_for_update(of=Meeting))
        track = db.get(MeetingTrack, track_id)
        if m is None or track is None:
            db.rollback()
            if m is None:
                _delete_mixed_audio(meeting_id, workspace_id)
            return {"skipped": "deleted"}
        if m.status in {MeetingStatus.QUEUED, MeetingStatus.TRANSCRIBING}:
            db.rollback()
            return {"skipped": "meeting is processing"}
        if m.status == MeetingStatus.SUMMARIZING:
            if track.merged:
                track.merged = False
                db.commit()
            else:
                db.rollback()
            notify_meeting(m)
            return {"pending": True}

        tr = m.transcript
        untouched = tr is None or (not tr.edited and m.summary is None)
        if not (force or untouched):
            if track.merged:
                track.merged = False
                db.commit()
            else:
                db.rollback()
            notify_meeting(m)
            return {"pending": True}

        merged, echoes = speaker_merge.replace_track(list(tr.segments) if tr else [], track.id, track.segments)
        if not merged:  # vẫn không có câu nào (track đến muộn cũng im lặng)
            track.merged = True
            db.commit()
            return {"empty": True}

        was_edited = bool(tr and tr.edited)
        if mix_meta is not None:
            m.audio_path, m.audio_filename, m.audio_size, m.audio_mime = mix_meta
        duration = max((tr.duration_sec or 0.0) if tr else 0.0, mixed_duration)
        # Gộp nhãn với lần nhận dạng trước: phần cũ hoặc phần mới dùng dự phòng thì vẫn giữ cảnh báo
        label = merge_model_labels(tr.stt_model if tr else None, model)
        tr = save_transcript(db, m, merged, label, duration, time.perf_counter() - t0)
        tr.edited = was_edited
        track.merged = True
        if m.status == MeetingStatus.FAILED:  # trước đó "không nhận ra lời nói" → giờ đã có
            m.status, m.error, m.progress = MeetingStatus.TRANSCRIBED, None, 100
        try:
            db.commit()
        except (StaleDataError, ObjectDeletedError, IntegrityError):
            db.rollback()
            db.expire_all()
            if db.get(Meeting, meeting_id) is None:
                _delete_mixed_audio(meeting_id, workspace_id)
                return {"skipped": "deleted"}
            raise
        notify_meeting(m)
        log.info("Cuộc họp %s: bổ sung ghi âm của %s (%d câu)", m.id, track.speaker_name, len(track.segments))
        return {"merged": True, "segments": len(track.segments), "echoes": len(echoes)}
