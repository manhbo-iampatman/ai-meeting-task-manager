"""Rà soát 01/12 — các điểm nhỏ sửa ngày 02/12:

- B9: sửa ngày họp → tự tính lại hạn chót của đầu việc CHƯA đẩy lên bảng (không đè hạn người duyệt đã chọn tay,
  không đổi việc đã lên bảng); không cho đổi khi đang xử lý.
- B11: trang Trạng thái hệ thống kiểm tra worker AI và LiveKit.
"""

from datetime import date, timedelta

import pytest

from app.api.routes import health as health_route
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models import ExtractedTask, ExtractedTaskStatus, Meeting, MeetingStatus
from tests.conftest import auth
from tests.test_summarize import FakeLLM, _run_job, _setup, fake_queue  # noqa: F401
from tests.test_worker_recovery import FakeRedis


def _iso(d: str | None) -> date | None:
    return date.fromisoformat(d) if d else None


# ---------- B9: đổi ngày họp ----------


def test_change_meeting_date_recomputes_only_auto_due_dates_of_pending_drafts(client, monkeypatch, fake_queue):  # noqa: F811
    nam, _, _, m = _setup(client)  # ngày họp 16/11/2026 (thứ Hai)
    mid = m["id"]
    client.post(f"/api/meetings/{mid}/summarize", headers=auth(nam))
    _run_job(monkeypatch, mid, FakeLLM())
    drafts = {t["due_text"]: t for t in client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()["extracted_tasks"]}
    friday, wednesday, tomorrow = drafts["thứ Sáu tuần này"], drafts["thứ Tư tuần sau"], drafts["ngày mai"]
    assert _iso(friday["due_date"]) == date(2026, 11, 20)

    # Người duyệt tự chọn hạn cho việc "ngày mai"; việc "thứ Tư tuần sau" coi như đã đẩy lên bảng
    manual = "2026-12-10"
    r = client.patch(f"/api/extracted-tasks/{tomorrow['id']}", json={"due_date": manual}, headers=auth(nam))
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        db.get(ExtractedTask, wednesday["id"]).status = ExtractedTaskStatus.ACCEPTED
        db.commit()

    r = client.patch(f"/api/meetings/{mid}", json={"meeting_date": "2026-11-23"}, headers=auth(nam))  # lùi 1 tuần
    assert r.status_code == 200, r.text
    after = {t["id"]: t for t in r.json()["extracted_tasks"]}
    assert r.json()["meeting_date"] == "2026-11-23"
    assert _iso(after[friday["id"]]["due_date"]) == date(2026, 11, 20) + timedelta(days=7)  # tính lại
    assert after[tomorrow["id"]]["due_date"] == manual  # hạn chọn tay giữ nguyên
    assert after[wednesday["id"]]["due_date"] == wednesday["due_date"]  # việc đã lên bảng giữ nguyên


def test_change_only_title_does_not_touch_due_dates(client, monkeypatch, fake_queue):  # noqa: F811
    nam, _, _, m = _setup(client)
    client.post(f"/api/meetings/{m['id']}/summarize", headers=auth(nam))
    _run_job(monkeypatch, m["id"], FakeLLM())
    before = [t["due_date"] for t in client.get(f"/api/meetings/{m['id']}", headers=auth(nam)).json()["extracted_tasks"]]
    r = client.patch(f"/api/meetings/{m['id']}", json={"title": "Họp tuần 1 (sửa tên)"}, headers=auth(nam))
    assert [t["due_date"] for t in r.json()["extracted_tasks"]] == before


def test_cannot_change_meeting_date_while_processing(client, fake_queue):  # noqa: F811
    nam, _, _, m = _setup(client)
    with SessionLocal() as db:
        db.get(Meeting, m["id"]).status = MeetingStatus.SUMMARIZING
        db.commit()
    r = client.patch(f"/api/meetings/{m['id']}", json={"meeting_date": "2026-11-23"}, headers=auth(nam))
    assert r.status_code == 409
    # Đổi tên thì vẫn được
    assert client.patch(f"/api/meetings/{m['id']}", json={"title": "Tên mới"}, headers=auth(nam)).status_code == 200


def test_member_cannot_change_meeting_date(client, fake_queue):  # noqa: F811
    _, lan, _, m = _setup(client)
    assert client.patch(f"/api/meetings/{m['id']}", json={"meeting_date": "2026-11-23"}, headers=auth(lan)).status_code == 403


# ---------- B11: trang Trạng thái kiểm tra worker và LiveKit ----------


class FakeWorker:
    def __init__(self, job_id=None):
        self.job_id = job_id

    def get_current_job_id(self):
        return self.job_id


@pytest.fixture
def fake_rq(monkeypatch):
    import rq

    state = {"workers": [], "waiting": 0, "redis": FakeRedis()}
    monkeypatch.setattr(rq.Worker, "all", classmethod(lambda cls, **kw: state["workers"]))
    monkeypatch.setattr(health_route, "redis_conn", state["redis"])
    monkeypatch.setattr(type(health_route.meeting_queue), "count", property(lambda self: state["waiting"]))
    return state


def test_worker_not_running_is_reported(fake_rq):
    fake_rq["waiting"] = 2
    r = health_route._check_worker()
    assert r["status"] == "error" and "chưa chạy" in r["detail"] and "2 việc" in r["detail"]


def test_idle_and_busy_worker_is_ok(fake_rq):
    from app.core.queue import job_alive_key

    fake_rq["workers"] = [FakeWorker()]
    assert health_route._check_worker() == {"status": "ok", "detail": "1 worker · đang rảnh"}

    fake_rq["workers"] = [FakeWorker("job-1")]
    fake_rq["redis"].set(job_alive_key("job-1"), "1", ex=60)
    r = health_route._check_worker()
    assert r["status"] == "ok" and "đang xử lý 1 việc" in r["detail"]


def test_worker_dead_mid_job_is_reported(fake_rq):
    fake_rq["workers"] = [FakeWorker("job-1")]  # còn đăng ký "đang chạy" nhưng không còn nhịp tim
    r = health_route._check_worker()
    assert r["status"] == "error" and "tắt giữa chừng" in r["detail"]


def test_worker_check_skips_redis_when_redis_is_down(fake_rq):
    fake_rq["workers"] = [FakeWorker()]
    r = health_route._check_worker(redis_ok=False)
    assert r["status"] == "error" and "Redis" in r["detail"]


def test_livekit_check(monkeypatch):
    from app.core import livekit as lk

    class Up:
        def room_count(self):
            return 1

    class Down:
        def room_count(self):
            raise lk.LiveKitError("không kết nối được")

    monkeypatch.setattr(lk, "get_livekit", lambda: Up())
    assert health_route._check_livekit()["status"] == "ok"
    monkeypatch.setattr(lk, "get_livekit", lambda: Down())
    assert health_route._check_livekit()["status"] == "error"

    # A5 (28/12): gợi ý sửa phải đúng với nơi LiveKit đang chạy — Docker trên máy hay LiveKit Cloud
    monkeypatch.setattr(get_settings(), "LIVEKIT_URL", "http://localhost:7880")
    assert "docker compose --profile lan up -d" in health_route._check_livekit()["detail"]
    monkeypatch.setattr(get_settings(), "LIVEKIT_URL", "wss://meetflow-demo.livekit.cloud")
    detail = health_route._check_livekit()["detail"]
    assert "LiveKit Cloud" in detail and "docker" not in detail.lower()


def test_health_has_worker_and_livekit(client):
    body = client.get("/api/health").json()
    for key in ("worker", "livekit"):
        assert body[key]["status"] in {"ok", "error"}
