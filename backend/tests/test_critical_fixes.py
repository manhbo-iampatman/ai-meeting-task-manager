"""Test Critical bug #1:
- PHẢI commit trạng thái `queued` / `summarizing` (và `room.finalized = True`) xuống PostgreSQL
  TRƯỚC khi đẩy job sang Redis (`meeting_queue.enqueue(..., job_id=job_id)`), và các route/service
  không được commit ghi đè trạng thái của worker đã hoàn thành / báo lỗi nhanh.
- Khi Redis tắt trong lúc `retry_meeting`: KHÔNG xóa biên bản & đầu việc nháp cũ, khôi phục trạng thái, trả 503.
- Khi Redis tắt trong lúc `summarize_meeting`: khôi phục trạng thái cũ (không kẹt `summarizing`), trả 503.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.ai.stt.base import Segment, TranscriptResult
from app.core import livekit as lk
from app.core import queue as queue_mod
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models import ExtractedTask, Meeting, MeetingRoom, MeetingStatus, MeetingSummary
from app.services import room_service
from app.workers import jobs
from tests.conftest import auth, register
from tests.test_rooms import FakeLiveKit, _open, _record, _setup as _setup_room
from tests.test_summarize import TRANSCRIPT, FakeLLM, _run_job


@pytest.fixture
def fake_livekit(monkeypatch):
    fake = FakeLiveKit()
    monkeypatch.setattr(lk, "get_livekit", lambda: fake)
    return fake


def _setup_workspace(client):
    nam = register(client, "nam@example.com", "Nguyễn Văn Nam")
    lan = register(client, "lan@example.com", "Trần Thị Lan")
    ws = client.post("/api/workspaces", json={"name": "Nhóm KLTN"}, headers=auth(nam)).json()
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(lan))
    return nam, lan, ws


def _make_reviewed_audio_meeting(client, monkeypatch, nam, ws) -> int:
    """Tạo cuộc họp audio đã nhận dạng và đã tóm tắt (có biên bản + 3 đầu việc nháp)."""

    class FakeSTT:
        name = "fake-whisper"

        def transcribe(self, audio_path, language="vi", on_progress=None, initial_prompt=None):
            segs = [Segment(0.0, 3.0, "Lan viết chương hai, nộp trước thứ Sáu tuần này nhé.")]
            return TranscriptResult(text=segs[0].text, segments=segs, duration_sec=3.0, processing_sec=0.1, model=self.name)

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", lambda *a, **kw: None)
    r = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp âm thanh", "meeting_date": "2026-11-16"},
        files={"file": ("hop.mp3", b"ID3" + b"x" * 300, "audio/mpeg")},
        headers=auth(nam),
    )
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    monkeypatch.setattr(jobs, "get_stt_provider", lambda: FakeSTT())
    jobs.process_meeting_job(mid)
    _run_job(monkeypatch, mid, FakeLLM())
    d = client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()
    assert d["status"] == MeetingStatus.REVIEW and d["summary"] is not None and len(d["extracted_tasks"]) == 3
    return mid


# ---------- 1. create_meeting: fast worker inside enqueue() is never clobbered ----------


def test_create_meeting_commits_queued_before_enqueue_and_preserves_fast_worker_state(client, monkeypatch):
    nam, _, ws = _setup_workspace(client)
    seen_before_worker: list[tuple[str, str | None]] = []

    def fast_failing_enqueue(func_path, meeting_id, **kwargs):
        with SessionLocal() as worker_db:
            m = worker_db.get(Meeting, meeting_id)
            assert m is not None
            seen_before_worker.append((m.status, m.job_id))
            assert m.status == MeetingStatus.QUEUED
            assert m.job_id == kwargs["job_id"] and m.job_id is not None
            # Worker báo lỗi cực nhanh ngay trước khi API quay về
            m.status = MeetingStatus.FAILED
            m.progress = 0
            m.error = "CUDA out of memory"
            worker_db.commit()

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", fast_failing_enqueue)
    r = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp 1", "meeting_date": "2026-11-16"},
        files={"file": ("hop1.mp3", b"ID3" + b"a" * 300, "audio/mpeg")},
        headers=auth(nam),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert len(seen_before_worker) == 1
    assert body["status"] == MeetingStatus.FAILED and body["error"] == "CUDA out of memory"

    with SessionLocal() as db:
        m = db.get(Meeting, body["id"])
        assert m.status == MeetingStatus.FAILED and m.error == "CUDA out of memory"

    # Trường hợp worker hoàn thành cực nhanh (transcribed 100%)
    def fast_succeeding_enqueue(func_path, meeting_id, **kwargs):
        with SessionLocal() as worker_db:
            m = worker_db.get(Meeting, meeting_id)
            assert m.status == MeetingStatus.QUEUED and m.job_id == kwargs["job_id"]
            m.status = MeetingStatus.TRANSCRIBED
            m.progress = 100
            worker_db.commit()

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", fast_succeeding_enqueue)
    r2 = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp 2", "meeting_date": "2026-11-16"},
        files={"file": ("hop2.mp3", b"ID3" + b"b" * 300, "audio/mpeg")},
        headers=auth(nam),
    )
    assert r2.status_code == 201 and r2.json()["status"] == MeetingStatus.TRANSCRIBED and r2.json()["progress"] == 100


# ---------- 2. summarize_meeting: fast worker & Redis down ----------


def test_summarize_meeting_commits_before_enqueue_and_preserves_fast_worker_failure(client, monkeypatch):
    nam, _, ws = _setup_workspace(client)
    mid = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp văn bản", "meeting_date": "2026-11-16", "text": TRANSCRIPT},
        headers=auth(nam),
    ).json()["id"]

    def fast_failing_llm_enqueue(func_path, meeting_id, **kwargs):
        with SessionLocal() as worker_db:
            m = worker_db.get(Meeting, meeting_id)
            assert m.status == MeetingStatus.SUMMARIZING
            assert m.job_id == kwargs["job_id"] and m.job_id is not None
            # Worker báo lỗi nhanh (vd: thiếu GEMINI_API_KEY / Ollama tắt)
            m.status = MeetingStatus.TRANSCRIBED
            m.progress = 100
            m.error = "Tóm tắt thất bại: Thiếu GEMINI_API_KEY"
            worker_db.commit()

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", fast_failing_llm_enqueue)
    r = client.post(f"/api/meetings/{mid}/summarize", headers=auth(nam))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == MeetingStatus.TRANSCRIBED
    assert r.json()["error"] == "Tóm tắt thất bại: Thiếu GEMINI_API_KEY"

    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        assert m.status == MeetingStatus.TRANSCRIBED and m.error == "Tóm tắt thất bại: Thiếu GEMINI_API_KEY"


def test_summarize_meeting_restores_status_and_returns_503_when_redis_is_down(client, monkeypatch):
    nam, _, ws = _setup_workspace(client)
    mid = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp văn bản", "meeting_date": "2026-11-16", "text": TRANSCRIPT},
        headers=auth(nam),
    ).json()["id"]

    def redis_down(*args, **kwargs):
        raise ConnectionError("Redis connection refused")

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", redis_down)
    r = client.post(f"/api/meetings/{mid}/summarize", headers=auth(nam))
    assert r.status_code == 503

    # Trạng thái được khôi phục về transcribed (KHÔNG bị treo vĩnh viễn ở summarizing)
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        assert m.status == MeetingStatus.TRANSCRIBED and m.progress == 100 and m.job_id is None


# ---------- 3. retry_meeting: fast worker & Redis down preserves old AI results ----------


def test_retry_meeting_commits_before_enqueue_and_preserves_fast_worker_state(client, monkeypatch):
    nam, _, ws = _setup_workspace(client)
    mid = _make_reviewed_audio_meeting(client, monkeypatch, nam, ws)

    def fast_failing_retry_enqueue(func_path, meeting_id, **kwargs):
        with SessionLocal() as worker_db:
            m = worker_db.get(Meeting, meeting_id)
            assert m.status == MeetingStatus.QUEUED
            assert m.job_id == kwargs["job_id"] and m.job_id is not None
            m.status = MeetingStatus.FAILED
            m.progress = 0
            m.error = "Audio codec error"
            worker_db.commit()

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", fast_failing_retry_enqueue)
    r = client.post(f"/api/meetings/{mid}/retry", headers=auth(nam))
    assert r.status_code == 200, r.text
    body = r.json()
    # Trạng thái failed của worker được giữ nguyên, đồng thời biên bản + đầu việc nháp cũ đã được xóa
    assert body["status"] == MeetingStatus.FAILED and body["error"] == "Audio codec error"
    assert body["summary"] is None and body["extracted_tasks"] == []

    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        assert m.status == MeetingStatus.FAILED and m.error == "Audio codec error"
        assert db.scalar(select(MeetingSummary).where(MeetingSummary.meeting_id == mid)) is None
        assert db.scalars(select(ExtractedTask).where(ExtractedTask.meeting_id == mid)).all() == []


def test_retry_meeting_preserves_old_summary_and_drafts_when_redis_is_down(client, monkeypatch):
    nam, _, ws = _setup_workspace(client)
    mid = _make_reviewed_audio_meeting(client, monkeypatch, nam, ws)

    def redis_down(*args, **kwargs):
        raise ConnectionError("Redis connection refused")

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", redis_down)
    r = client.post(f"/api/meetings/{mid}/retry", headers=auth(nam))
    assert r.status_code == 503

    # Biên bản & 3 đầu việc nháp cũ PHẢI còn nguyên vẹn, trạng thái khôi phục về review
    d = client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()
    assert d["status"] == MeetingStatus.REVIEW
    assert d["summary"] is not None and d["summary"]["topic"] == "Họp tuần nhóm khóa luận"
    assert len(d["extracted_tasks"]) == 3


def test_create_audio_meeting_marks_failed_when_redis_is_down(client, monkeypatch):
    nam, _, ws = _setup_workspace(client)
    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("down")))
    r = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp offline Redis", "meeting_date": "2026-11-16"},
        files={"file": ("hop.mp3", b"ID3" + b"z" * 300, "audio/mpeg")},
        headers=auth(nam),
    )
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == MeetingStatus.FAILED and "Redis" in (body["error"] or "")


# ---------- 4. try_finalize (finish_track & reconcile): commits finalized+queued before enqueue ----------


def test_try_finalize_via_finish_track_commits_before_enqueue_and_preserves_fast_worker(
    client, fake_livekit, monkeypatch
):
    nam, lan, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    _record(client, nam, code, "0|2|Chào mọi người.")
    lan_track = _record(client, lan, code, "3|5|Em chào anh.", finish=False)
    mid = client.post(f"/api/rooms/{code}/end", headers=auth(nam)).json()["meeting_id"]

    def fast_failing_online_enqueue(func_path, meeting_id, **kwargs):
        with SessionLocal() as worker_db:
            room = worker_db.query(MeetingRoom).one()
            m = worker_db.get(Meeting, meeting_id)
            assert room.finalized is True
            assert m.status == MeetingStatus.QUEUED
            assert m.status_note is None
            assert m.job_id == kwargs["job_id"] and m.job_id is not None
            m.status = MeetingStatus.FAILED
            m.error = "Fast online worker error"
            worker_db.commit()

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", fast_failing_online_enqueue)
    assert client.post(f"/api/room-tracks/{lan_track}/finish", headers=auth(lan)).status_code == 200

    with SessionLocal() as db:
        room = db.query(MeetingRoom).one()
        m = db.get(Meeting, mid)
        assert room.finalized is True
        assert m.status == MeetingStatus.FAILED and m.error == "Fast online worker error"


def test_try_finalize_via_reconcile_commits_before_enqueue_and_preserves_fast_worker(
    client, fake_livekit, monkeypatch
):
    nam, lan, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    _record(client, nam, code, "0|2|Chào mọi người.")
    _record(client, lan, code, "3|5|Em chào anh.", finish=False)
    mid = client.post(f"/api/rooms/{code}/end", headers=auth(nam)).json()["meeting_id"]

    def fast_finishing_online_enqueue(func_path, meeting_id, **kwargs):
        with SessionLocal() as worker_db:
            room = worker_db.query(MeetingRoom).one()
            m = worker_db.get(Meeting, meeting_id)
            assert room.finalized is True
            assert m.status == MeetingStatus.QUEUED and m.status_note is None
            assert m.job_id == kwargs["job_id"] and m.job_id is not None
            m.status = MeetingStatus.TRANSCRIBED
            m.progress = 100
            worker_db.commit()

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", fast_finishing_online_enqueue)

    with SessionLocal() as db:
        room = db.query(MeetingRoom).one()
        room.ended_at -= timedelta(seconds=get_settings().ROOM_UPLOAD_WAIT_SEC + 1)
        db.commit()
        room_service.reconcile(db)

    with SessionLocal() as db:
        room = db.query(MeetingRoom).one()
        m = db.get(Meeting, mid)
        assert room.finalized is True
        assert m.status == MeetingStatus.TRANSCRIBED and m.progress == 100
