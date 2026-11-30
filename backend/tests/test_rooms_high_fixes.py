"""Test các lỗi High ở phần phòng họp, cuộc họp, AI polish và đẩy lên bảng:
#4, #5, #6, #7, #15 (polish_transcript), #20 (push_to_board), #22 (push / summarize / retry).
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from app.api.routes import meetings as meetings_route
from app.core import livekit as lk
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models import (
    ExtractedTask,
    Meeting,
    MeetingRoom,
    MeetingStatus,
    MeetingTrack,
    Notification,
    RoomStatus,
    Task,
    WorkspaceMember,
)
from app.services import meeting_service, room_service
from tests.conftest import auth, register
from tests.test_rooms import FakeLiveKit, _open, _record, _setup as _setup_room
from tests.test_summarize import TRANSCRIPT, FakeLLM, _run_job


@pytest.fixture
def fake_livekit(monkeypatch):
    fake = FakeLiveKit()
    monkeypatch.setattr(lk, "get_livekit", lambda: fake)
    return fake


@pytest.fixture
def fake_queue(monkeypatch):
    lock = threading.Lock()
    queued = {"meetings": [], "late": [], "summaries": []}

    def fake_enqueue(meeting):
        with lock:
            queued["meetings"].append(meeting.id)
        meeting.status, meeting.progress, meeting.error, meeting.status_note = MeetingStatus.QUEUED, 0, None, None

    def fake_summarize(meeting):
        with lock:
            queued["summaries"].append(meeting.id)
        meeting.status, meeting.progress, meeting.error = MeetingStatus.SUMMARIZING, 0, None

    monkeypatch.setattr(meeting_service, "enqueue_transcription", fake_enqueue)
    monkeypatch.setattr(meeting_service, "enqueue_summarization", fake_summarize)
    monkeypatch.setattr(
        meeting_service,
        "enqueue_late_track",
        lambda track_id, force=False: queued["late"].append((track_id, force)),
    )
    return queued


def _setup_review_meeting(client, monkeypatch):
    """Nam (trưởng nhóm) + Lan (người tải cuộc họp) → cả hai đều có quyền duyệt & đẩy lên bảng."""
    nam = register(client, "nam@example.com", "Nguyễn Văn Nam")
    lan = register(client, "lan@example.com", "Trần Thị Lan")
    ws = client.post("/api/workspaces", json={"name": "Nhóm KLTN"}, headers=auth(nam)).json()
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(lan))
    r = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp tuần 1", "meeting_date": "2026-11-16", "text": TRANSCRIPT},
        headers=auth(lan),
    )
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    _run_job(monkeypatch, mid, FakeLLM())
    return nam, lan, ws, mid


# ---------- Bug #4: try_finalize with 0 tracks must NOT fail immediately ----------


def test_try_finalize_waits_when_zero_tracks_then_fails_after_timeout(client, fake_livekit, fake_queue):
    nam, _, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    assert client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam)).status_code == 200

    # Kết thúc phòng ngay khi chưa kịp có track nào (tracks == [])
    r = client.post(f"/api/rooms/{code}/end", headers=auth(nam))
    assert r.status_code == 200
    mid = r.json()["meeting_id"]
    assert mid is not None

    # Ở giây 0: KHÔNG được báo failed ngay (all([]) == True bug), phải chờ đủ ROOM_UPLOAD_WAIT_SEC
    detail = client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()
    assert detail["status"] == MeetingStatus.UPLOADED
    assert detail["status_note"] == room_service.WAITING_NOTE

    with SessionLocal() as db:
        room = db.query(MeetingRoom).one()
        assert room.finalized is False
        room_service.reconcile(db)
        db.refresh(room)
        assert room.finalized is False
        assert db.get(Meeting, mid).status == MeetingStatus.UPLOADED

        # Qua hết ROOM_UPLOAD_WAIT_SEC mà vẫn không có track nào → mới chốt failed
        room.ended_at -= timedelta(seconds=get_settings().ROOM_UPLOAD_WAIT_SEC + 1)
        db.commit()
        room_service.reconcile(db)
        db.refresh(room)
        m = db.get(Meeting, mid)
        assert room.finalized is True
        assert m.status == MeetingStatus.FAILED
        assert "Không nhận được ghi âm" in (m.error or "")
        assert fake_queue["meetings"] == []


# ---------- Bug #5 & #6: Row locking across create_track, end_room, finish_track, try_finalize ----------


def test_create_track_and_end_room_race_never_orphans_track(client, fake_livekit, fake_queue):
    nam, lan, ws = _setup_room(client)

    for _ in range(3):
        code = _open(client, nam, ws)["code"]
        assert client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam)).status_code == 200
        barrier = threading.Barrier(2)

        def do_create():
            barrier.wait(timeout=5)
            return client.post(f"/api/rooms/{code}/tracks", json={"mime": "audio/webm"}, headers=auth(lan))

        def do_end():
            barrier.wait(timeout=5)
            return client.post(f"/api/rooms/{code}/end", headers=auth(nam))

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_create = pool.submit(do_create)
            f_end = pool.submit(do_end)
            r_create, r_end = f_create.result(timeout=10), f_end.result(timeout=10)

        assert r_end.status_code == 200, r_end.text
        mid = r_end.json()["meeting_id"]
        assert mid is not None
        assert r_create.status_code in (201, 409), r_create.text

        with SessionLocal() as db:
            room = room_service.get_room_by_code(db, code)
            tracks = db.scalars(select(MeetingTrack).where(MeetingTrack.room_id == room.id)).all()
            if r_create.status_code == 201:
                assert len(tracks) == 1
                # Track mở thành công PHẢI luôn được gắn đúng meeting_id (không bao giờ bị None mồ côi)
                assert tracks[0].meeting_id == mid
            else:
                assert tracks == []


def test_finish_track_waits_for_inflight_append_chunk_and_backfills_meeting_id(client, fake_livekit, fake_queue):
    nam, lan, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    tid = client.post(f"/api/rooms/{code}/tracks", json={"mime": "audio/webm"}, headers=auth(lan)).json()["track_id"]
    mid = client.post(f"/api/rooms/{code}/end", headers=auth(nam)).json()["meeting_id"]

    # Giả lập 2 tình huống cùng lúc:
    # (a) track bị thiếu meeting_id (defense-in-depth backfill)
    # (b) append_chunk đang giữ khóa dòng MeetingTrack và sắp commit khúc cuối
    lock_held = threading.Event()

    def simulate_inflight_chunk():
        with SessionLocal() as db:
            track = db.scalar(select(MeetingTrack).where(MeetingTrack.id == tid).with_for_update())
            track.meeting_id = None  # giả lập track mồ côi để kiểm tra backfill
            lock_held.set()
            time.sleep(0.15)
            path = room_service.track_abspath(track)
            path.write_bytes(b"0|2|Xin chao.")
            track.size = 13
            track.next_seq = 1
            db.commit()

    def do_finish():
        assert lock_held.wait(timeout=5)
        return client.post(f"/api/room-tracks/{tid}/finish", headers=auth(lan))

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_chunk = pool.submit(simulate_inflight_chunk)
        f_fin = pool.submit(do_finish)
        f_chunk.result(timeout=10)
        r_fin = f_fin.result(timeout=10)

    assert r_fin.status_code == 200, r_fin.text
    assert r_fin.json()["next_seq"] == 1
    # finish_track đã đợi chunk cuối commit nên thấy size == 13 → enqueue nhận dạng (không bị failed vì size == 0)
    assert fake_queue["meetings"] == [mid]
    with SessionLocal() as db:
        t = db.get(MeetingTrack, tid)
        assert t.finished is True and t.size == 13 and t.meeting_id == mid
        assert db.get(Meeting, mid).status == MeetingStatus.QUEUED


def test_concurrent_end_room_creates_only_one_meeting(client, fake_livekit, fake_queue):
    nam, lan, ws = _setup_room(client)
    # Lan mở phòng (chủ phòng), Nam là trưởng nhóm → cả hai đều có quyền kết thúc phòng
    code = _open(client, lan, ws)["code"]
    assert client.post(f"/api/rooms/{code}/recording/start", headers=auth(lan)).status_code == 200
    _record(client, lan, code, "0|2|Chào mọi người.", finish=False)

    barrier = threading.Barrier(2)

    def do_end(who):
        barrier.wait(timeout=5)
        return client.post(f"/api/rooms/{code}/end", headers=auth(who))

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(do_end, nam)
        f2 = pool.submit(do_end, lan)
        r1, r2 = f1.result(timeout=10), f2.result(timeout=10)

    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    assert r1.json()["meeting_id"] == r2.json()["meeting_id"]
    with SessionLocal() as db:
        assert db.query(Meeting).count() == 1


def test_concurrent_finish_track_enqueues_transcription_only_once(client, fake_livekit, fake_queue):
    nam, lan, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    t_nam = _record(client, nam, code, "0|2|Chào mọi người.", finish=False)
    t_lan = _record(client, lan, code, "3|5|Em chào anh.", finish=False)
    mid = client.post(f"/api/rooms/{code}/end", headers=auth(nam)).json()["meeting_id"]
    assert fake_queue["meetings"] == []

    barrier = threading.Barrier(2)

    def do_finish(tid, who):
        barrier.wait(timeout=5)
        return client.post(f"/api/room-tracks/{tid}/finish", headers=auth(who))

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(do_finish, t_nam, nam)
        f2 = pool.submit(do_finish, t_lan, lan)
        r1, r2 = f1.result(timeout=10), f2.result(timeout=10)

    assert r1.status_code == 200 and r2.status_code == 200
    # Đúng 1 job nhận dạng được đẩy, không bao giờ đẩy 2 lần
    assert fake_queue["meetings"] == [mid]
    with SessionLocal() as db:
        assert db.query(MeetingRoom).one().finalized is True
        assert db.get(Meeting, mid).status == MeetingStatus.QUEUED


# ---------- Bug #7: reconcile must not overwrite fresh DB state across slow LiveKit calls ----------


def test_reconcile_reloads_fresh_room_after_slow_livekit_preserves_recording_on_host_transfer(
    client, fake_livekit, fake_queue
):
    nam, lan, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    lan_id = lan["_user"]["id"]

    with SessionLocal() as db:
        room = db.query(MeetingRoom).one()
        room.first_joined_at = room_service.now_utc() - timedelta(minutes=5)
        room.host_absent_since = room_service.now_utc() - timedelta(seconds=get_settings().ROOM_HOST_ABSENT_SEC + 10)
        db.commit()

    fake_livekit.inside[code] = [lan_id]
    orig_participants = fake_livekit.participant_ids
    started_during_call = {"done": False}

    def slow_participants(room_code):
        # Đúng lúc reconcile đang chờ LiveKit trả lời, trưởng nhóm bấm "Bắt đầu ghi âm"
        if not started_during_call["done"] and room_code == code:
            started_during_call["done"] = True
            r = client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
            assert r.status_code == 200
        return orig_participants(room_code)

    fake_livekit.participant_ids = slow_participants

    with SessionLocal() as db:
        room_service.reconcile(db)
        room = db.query(MeetingRoom).one()
        assert room.host_id == lan_id
        assert room.recording == "on"
        assert room.recording_started_at is not None

    # Metadata đẩy lên LiveKit sau khi nhượng quyền PHẢI giữ recording="on" (không bị ghi đè về "idle")
    assert fake_livekit.rooms[code]["host_id"] == lan_id
    assert fake_livekit.rooms[code]["recording"] == "on"
    assert fake_livekit.rooms[code]["recording_started_at"] is not None


def test_reconcile_idle_close_sees_recording_started_during_livekit_call(client, fake_livekit, fake_queue):
    nam, _, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    with SessionLocal() as db:
        room = db.query(MeetingRoom).one()
        room.first_joined_at = room_service.now_utc() - timedelta(minutes=5)
        room.empty_since = room_service.now_utc() - timedelta(seconds=get_settings().ROOM_EMPTY_CLOSE_SEC + 10)
        db.commit()

    fake_livekit.inside[code] = []
    orig_participants = fake_livekit.participant_ids
    started = {"done": False}

    def slow_participants(room_code):
        if not started["done"] and room_code == code:
            started["done"] = True
            assert client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam)).status_code == 200
        return orig_participants(room_code)

    fake_livekit.participant_ids = slow_participants

    with SessionLocal() as db:
        room_service.reconcile(db)
        room = db.query(MeetingRoom).one()
        assert room.status == RoomStatus.ENDED
        # Không bị mất cuộc họp do đọc nhầm recording_started_at = None cũ
        assert room.meeting_id is not None
        assert db.get(Meeting, room.meeting_id) is not None


# ---------- Bug #15 (polish part): polish_transcript does not overwrite concurrent edits ----------


def test_polish_transcript_rejects_when_edited_concurrently_without_overwriting(client, monkeypatch):
    nam, lan, ws, mid = _setup_review_meeting(client, monkeypatch)
    d = client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()
    segs = d["transcript"]["segments"]

    def slow_polish(segments, member_names):
        # Trong lúc Gemini đang chạy, người dùng sửa tay bản ghi → phải không bị block bởi lock DB
        edited = [dict(s) for s in segs]
        edited[0]["text"] = "Bản sửa tay quan trọng của Nam."
        r_edit = client.put(f"/api/meetings/{mid}/transcript", json={"segments": edited}, headers=auth(nam))
        assert r_edit.status_code == 200, r_edit.text
        return [{**s, "text": "Bản AI sửa đè cũ."} for s in segments]

    monkeypatch.setattr(meetings_route, "polish_transcript_segments", slow_polish)

    r = client.post(f"/api/meetings/{mid}/polish-transcript", headers=auth(lan))
    assert r.status_code == 409
    assert "đã thay đổi" in r.json()["detail"]

    # Bản sửa tay của Nam phải được giữ nguyên 100%
    after = client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()
    assert after["transcript"]["segments"][0]["text"] == "Bản sửa tay quan trọng của Nam."


def test_polish_transcript_rejects_when_deleted_or_processing_during_llm(client, monkeypatch, fake_queue):
    nam, lan, ws, mid = _setup_review_meeting(client, monkeypatch)

    # Tình huống 1: có người bấm Tóm tắt (status → summarizing) trong lúc AI đang sửa chính tả
    def polish_while_summarizing(segments, member_names):
        r_sum = client.post(f"/api/meetings/{mid}/summarize", headers=auth(nam))
        assert r_sum.status_code == 200
        return segments

    monkeypatch.setattr(meetings_route, "polish_transcript_segments", polish_while_summarizing)
    r1 = client.post(f"/api/meetings/{mid}/polish-transcript", headers=auth(lan))
    assert r1.status_code == 409

    # Đặt lại về review để thử tình huống 2: cuộc họp bị xóa trong lúc AI đang sửa chính tả
    with SessionLocal() as db:
        db.get(Meeting, mid).status = MeetingStatus.REVIEW
        db.commit()

    def polish_while_deleting(segments, member_names):
        r_del = client.delete(f"/api/meetings/{mid}", headers=auth(nam))
        assert r_del.status_code == 204
        return segments

    monkeypatch.setattr(meetings_route, "polish_transcript_segments", polish_while_deleting)
    r2 = client.post(f"/api/meetings/{mid}/polish-transcript", headers=auth(lan))
    assert r2.status_code == 404


# ---------- Bug #20 (push part): removed workspace member is NOT assigned or notified ----------


def test_push_to_board_clears_ex_member_assignee_and_skips_notification(client, monkeypatch):
    nam, lan, ws, mid = _setup_review_meeting(client, monkeypatch)
    lan_id = lan["_user"]["id"]
    board_id = ws["boards"][0]["id"]

    # Xác nhận nháp ban đầu giao cho Lan
    drafts = client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()["extracted_tasks"]
    assert drafts[0]["assignee"]["id"] == lan_id

    # Xóa Lan khỏi bảng workspace_members trực tiếp (mô phỏng draft cũ vẫn trỏ tới ex-member)
    with SessionLocal() as db:
        db.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == ws["id"],
                WorkspaceMember.user_id == lan_id,
            )
        )
        db.commit()

    r = client.post(f"/api/meetings/{mid}/push", json={"board_id": board_id}, headers=auth(nam))
    assert r.status_code == 200, r.text

    # Nháp và thẻ trên bảng đều KHÔNG còn giao cho Lan (đã bị xóa khỏi nhóm)
    pushed_draft = r.json()["extracted_tasks"][0]
    assert pushed_draft["assignee"] is None
    board = client.get(f"/api/boards/{board_id}", headers=auth(nam)).json()
    card = next(t for t in board["columns"][0]["tasks"] if t["title"] == "Viết chương 2")
    assert card["assignee"] is None

    # Lan KHÔNG nhận được thông báo task_assigned
    with SessionLocal() as db:
        lan_notifs = db.scalars(
            select(Notification).where(Notification.user_id == lan_id, Notification.type == "task_assigned")
        ).all()
        assert lan_notifs == []


# ---------- Bug #22: concurrent push_to_board, summarize_meeting, retry_meeting ----------


def test_concurrent_push_to_board_creates_single_set_of_cards_and_keeps_f18_links(client, monkeypatch):
    nam, lan, ws, mid = _setup_review_meeting(client, monkeypatch)
    board_id = ws["boards"][0]["id"]
    lan_id = lan["_user"]["id"]
    barrier = threading.Barrier(2)

    def do_push(who):
        barrier.wait(timeout=5)
        return client.post(f"/api/meetings/{mid}/push", json={"board_id": board_id}, headers=auth(who))

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(do_push, nam)
        f2 = pool.submit(do_push, lan)
        r1, r2 = f1.result(timeout=10), f2.result(timeout=10)

    assert {r1.status_code, r2.status_code} == {200, 400}, (r1.status_code, r1.text, r2.status_code, r2.text)

    with SessionLocal() as db:
        tasks = db.scalars(select(Task).where(Task.board_id == board_id)).all()
        drafts = db.scalars(select(ExtractedTask).where(ExtractedTask.meeting_id == mid)).all()
        # Đúng 3 thẻ trên bảng (không bị nhân đôi thành 6) và liên kết F18 nguyên vẹn
        assert len(tasks) == 3
        assert {d.task_id for d in drafts} == {t.id for t in tasks}
        # Không gửi gấp đôi thông báo giao việc
        notifs = db.scalars(
            select(Notification).where(Notification.user_id == lan_id, Notification.type == "task_assigned")
        ).all()
        assert len(notifs) <= 1


def test_concurrent_summarize_and_retry_enqueue_only_once(client, monkeypatch, fake_queue):
    nam, lan, ws, mid = _setup_review_meeting(client, monkeypatch)

    # 1. Hai người bấm "Tóm tắt" cùng lúc → chỉ 1 job được đẩy, request thứ 2 nhận 409
    barrier = threading.Barrier(2)

    def do_summarize(who):
        barrier.wait(timeout=5)
        return client.post(f"/api/meetings/{mid}/summarize", headers=auth(who))

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(do_summarize, nam)
        f2 = pool.submit(do_summarize, lan)
        r1, r2 = f1.result(timeout=10), f2.result(timeout=10)

    assert {r1.status_code, r2.status_code} == {200, 409}
    assert fake_queue["summaries"] == [mid]

    # 2. Hai người bấm "Thử lại" cùng lúc trên cuộc họp có ghi âm → chỉ 1 job được đẩy
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        m.source_type = "audio"
        m.audio_path = "meetings/fake.mp3"
        m.status = MeetingStatus.FAILED
        db.commit()

    barrier2 = threading.Barrier(2)

    def do_retry(who):
        barrier2.wait(timeout=5)
        return client.post(f"/api/meetings/{mid}/retry", headers=auth(who))

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(do_retry, nam)
        f2 = pool.submit(do_retry, lan)
        rr1, rr2 = f1.result(timeout=10), f2.result(timeout=10)

    assert {rr1.status_code, rr2.status_code} == {200, 409}
    assert fake_queue["meetings"] == [mid]
