"""Lỗi nặng #1 (rà soát 01/12): worker tắt giữa chừng → cuộc họp KẸT mãi ở "đang xử lý".

Trước khi sửa: cuộc họp ở `transcribing` / `summarizing` vĩnh viễn, nút "Thử lại" bị API từ chối (409).
Sau khi sửa: lần khởi động sau, worker chuyển cuộc họp đó sang "bị gián đoạn" để người dùng bấm chạy lại.
"""

import time

import pytest

from app.core.database import SessionLocal
from app.models import Meeting, MeetingStatus, MeetingSummary
from app.services import meeting_service as svc
from app.workers import recovery
from tests.conftest import auth, register


def _meeting(client) -> tuple[dict, int]:
    nam = register(client, "nam@example.com", "Nguyễn Văn Nam")
    ws = client.post("/api/workspaces", json={"name": "Nhóm KLTN"}, headers=auth(nam)).json()
    r = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp tuần", "meeting_date": "2026-12-01", "text": "Lan viết chương hai.\nDuy gửi thầy bản nháp."},
        headers=auth(nam),
    )
    assert r.status_code == 201, r.text
    return nam, r.json()["id"]


def _set(mid: int, **fields) -> None:
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        for k, v in fields.items():
            setattr(m, k, v)
        db.commit()


def _state(mid: int) -> dict:
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        return {
            "status": m.status,
            "error": m.error,
            "job_id": m.job_id,
            "progress": m.progress,
            "segments": len(m.transcript.segments) if m.transcript else 0,
            "has_summary": m.summary is not None,
        }


def _recover(is_alive, grace_sec: float = 0) -> list[int]:
    with SessionLocal() as db:
        return recovery.recover_interrupted_meetings(db, is_alive, grace_sec=grace_sec)


def test_transcribing_with_dead_job_becomes_failed_and_retry_works(client, monkeypatch):
    nam, mid = _meeting(client)
    _set(mid, status=MeetingStatus.TRANSCRIBING, job_id="job-chet", progress=40, source_type="audio", audio_path="1/a.wav")

    # Đúng lỗi cũ: kẹt "đang xử lý" → không bấm Thử lại được
    assert client.post(f"/api/meetings/{mid}/retry", headers=auth(nam)).status_code == 409

    assert _recover(lambda job_id: False) == [mid]
    s = _state(mid)
    assert s["status"] == MeetingStatus.FAILED
    assert s["error"] == recovery.INTERRUPTED_TRANSCRIBE and "Thử lại" in s["error"]
    assert s["job_id"] is None and s["progress"] == 0

    def fake_enqueue(meeting, **kwargs):
        meeting.status, meeting.progress, meeting.error = MeetingStatus.QUEUED, 0, None

    monkeypatch.setattr(svc, "enqueue_transcription", fake_enqueue)
    r = client.post(f"/api/meetings/{mid}/retry", headers=auth(nam))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == MeetingStatus.QUEUED


def test_queued_meeting_whose_job_is_lost_also_becomes_failed(client):
    _, mid = _meeting(client)
    _set(mid, status=MeetingStatus.QUEUED, job_id="mat-khoi-redis")
    assert _recover(lambda job_id: False) == [mid]
    assert _state(mid)["status"] == MeetingStatus.FAILED


def test_jobs_still_waiting_or_running_are_left_alone(client):
    _, mid = _meeting(client)
    _set(mid, status=MeetingStatus.QUEUED, job_id="dang-cho")
    asked: list[str | None] = []

    def alive(job_id):
        asked.append(job_id)
        return True

    assert _recover(alive) == []
    assert asked == ["dang-cho"]
    assert _state(mid)["status"] == MeetingStatus.QUEUED


def test_finished_meetings_are_not_checked(client):
    _, mid = _meeting(client)  # dán văn bản → `transcribed`, không phải trạng thái "đang xử lý"
    assert _recover(lambda job_id: pytest.fail("không được hỏi Redis cho cuộc họp đã xong")) == []
    assert _state(mid)["status"] == MeetingStatus.TRANSCRIBED


def test_interrupted_summary_keeps_transcript_and_old_summary(client, monkeypatch):
    nam, mid = _meeting(client)
    with SessionLocal() as db:
        db.add(MeetingSummary(meeting_id=mid, summary={"topic": "Biên bản cũ"}))
        db.commit()
    _set(mid, status=MeetingStatus.SUMMARIZING, job_id="tom-tat-do", progress=50)

    assert _recover(lambda job_id: False) == [mid]
    s = _state(mid)
    assert s["status"] == MeetingStatus.REVIEW  # còn biên bản cũ → vẫn ở bước duyệt
    assert s["error"] == recovery.INTERRUPTED_SUMMARY and "Tóm tắt lại" in s["error"]
    assert s["segments"] == 2 and s["has_summary"]
    assert s["job_id"] is None

    def fake_summarize(meeting):
        meeting.status, meeting.progress, meeting.error = MeetingStatus.SUMMARIZING, 0, None

    monkeypatch.setattr(svc, "enqueue_summarization", fake_summarize)
    r = client.post(f"/api/meetings/{mid}/summarize", headers=auth(nam))
    assert r.status_code == 200, r.text


def test_interrupted_first_summary_goes_back_to_transcribed(client):
    _, mid = _meeting(client)
    _set(mid, status=MeetingStatus.SUMMARIZING, job_id="tom-tat-lan-dau")
    assert _recover(lambda job_id: False) == [mid]
    s = _state(mid)
    assert s["status"] == MeetingStatus.TRANSCRIBED and s["segments"] == 2


def test_job_that_appears_during_grace_period_is_not_marked(client):
    """API ghi `job_id` xuống CSDL rồi mới đẩy lên Redis → lần hỏi đầu có thể chưa thấy việc."""
    _, mid = _meeting(client)
    _set(mid, status=MeetingStatus.SUMMARIZING, job_id="vua-bam")
    calls = {"n": 0}

    def alive(job_id):
        calls["n"] += 1
        return calls["n"] > 1  # lần 2 (sau khi chờ) đã thấy

    assert _recover(alive, grace_sec=0.01) == []
    assert calls["n"] == 2
    assert _state(mid)["status"] == MeetingStatus.SUMMARIZING


def test_meeting_restarted_by_user_meanwhile_is_not_overwritten(client):
    _, mid = _meeting(client)
    _set(mid, status=MeetingStatus.TRANSCRIBING, job_id="cu")

    def alive(job_id):
        _set(mid, status=MeetingStatus.QUEUED, job_id="moi")  # người dùng vừa bấm chạy lại
        return False

    assert _recover(alive) == []
    s = _state(mid)
    assert s["status"] == MeetingStatus.QUEUED and s["job_id"] == "moi"


def test_redis_down_marks_nothing(client):
    _, mid = _meeting(client)
    _set(mid, status=MeetingStatus.TRANSCRIBING, job_id="x")

    def redis_down(job_id):
        raise ConnectionError("Redis tắt")

    with pytest.raises(ConnectionError):
        _recover(redis_down)
    assert _state(mid)["status"] == MeetingStatus.TRANSCRIBING


# ---------- Hỏi Redis: việc còn sống không? ----------


class FakeRedis:
    def __init__(self):
        self.data: dict[str, str] = {}
        self.sets: list[tuple[str, int | None]] = []

    def set(self, key, value, ex=None):
        self.data[key] = value
        self.sets.append((key, ex))

    def delete(self, key):
        self.data.pop(key, None)

    def exists(self, key):
        return int(key in self.data)


def _fake_rq(monkeypatch, jobs: dict[str, str], queued_ids: set[str]):
    from rq.exceptions import NoSuchJobError
    from rq.job import JobStatus

    class FakeJob:
        def __init__(self, job_id):
            self.id, self.origin = job_id, "meetings"

        @classmethod
        def fetch(cls, job_id, connection):
            if job_id not in jobs:
                raise NoSuchJobError(job_id)
            return cls(job_id)

        def get_status(self, refresh=True):
            return JobStatus(jobs[self.id])

    class FakeQueue:
        def __init__(self, name, connection):
            pass

        def get_job_position(self, job_id):
            return 0 if job_id in queued_ids else None

    monkeypatch.setattr(recovery, "Job", FakeJob)
    monkeypatch.setattr(recovery, "Queue", FakeQueue)


def test_job_still_alive_rules(monkeypatch):
    jobs = {
        "cho": "queued",
        "cho-nhung-hang-doi-da-xoa": "queued",
        "hen-gio": "scheduled",
        "dang-chay-con-tho": "started",
        "dang-chay-da-chet": "started",
        "loi": "failed",
        "xong": "finished",
        "dung": "stopped",
    }
    _fake_rq(monkeypatch, jobs, queued_ids={"cho"})
    conn = FakeRedis()
    conn.set(recovery.alive_key("dang-chay-con-tho"), "1", ex=60)

    alive = {j: recovery.job_still_alive(conn, j) for j in [*jobs, "khong-ton-tai", None]}
    assert alive == {
        "cho": True,
        "cho-nhung-hang-doi-da-xoa": False,
        "hen-gio": True,
        "dang-chay-con-tho": True,
        "dang-chay-da-chet": False,
        "loi": False,
        "xong": False,
        "dung": False,
        "khong-ton-tai": False,
        None: False,
    }


def test_job_heartbeat_keeps_key_alive_then_removes_it():
    conn = FakeRedis()
    key = recovery.alive_key("abc")
    with recovery.JobHeartbeat(conn, "abc", every=0.01, ttl=60):
        time.sleep(0.08)
        assert conn.exists(key)
    assert not conn.exists(key)  # xong việc → xóa ngay
    assert len(conn.sets) >= 2 and all(k == key and ex == 60 for k, ex in conn.sets)


def test_worker_runs_every_job_inside_heartbeat(monkeypatch):
    from rq import SimpleWorker

    from app.workers.worker import WindowsSimpleWorker

    conn = FakeRedis()
    seen: list[bool] = []

    class FakeJob:
        id = "job-1"

    monkeypatch.setattr(SimpleWorker, "execute_job", lambda self, job, queue: seen.append(bool(conn.exists(recovery.alive_key(job.id)))))
    w = WindowsSimpleWorker.__new__(WindowsSimpleWorker)
    w.connection = conn
    w.execute_job(FakeJob(), None)
    assert seen == [True]
    assert not conn.exists(recovery.alive_key("job-1"))
