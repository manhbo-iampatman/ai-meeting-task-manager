"""F22–F25 (02/12/2026): công tắc email, email "bạn được giao việc" (F23), chuông + email "đã hoàn thành" (F24),
email tổng kết cuối ngày cho trưởng nhóm (F25). Không gửi email thật: thay `send_email` bằng bản ghi lại."""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.config import Settings
from app.core.database import SessionLocal
from app.models import Board, BoardColumn, Task, User, Workspace
from app.services import digest_service, email_service
from tests.conftest import auth
from tests.test_review import _board, _card, _push, _setup, fake_queue  # noqa: F401


@pytest.fixture
def outbox(monkeypatch):
    sent: list[email_service.Email] = []
    monkeypatch.setattr(email_service, "send_email", lambda e: sent.append(e) or True)
    return sent


def _set_email(client, h, on: bool) -> None:
    r = client.patch("/api/auth/me", json={"email_notifications": on}, headers=auth(h))
    assert r.status_code == 200 and r.json()["email_notifications"] is on


def _done_column(client, h, board_id) -> int:
    return next(c["id"] for c in _board(client, h, board_id)["columns"] if c["is_done"])


def _todo_column(client, h, board_id) -> int:
    return next(c["id"] for c in _board(client, h, board_id)["columns"] if not c["is_done"])


# ---------- Công tắc "Nhận email thông báo" ----------


def test_email_switch_in_profile(client, monkeypatch):
    nam, lan, _, ws, _ = _setup(client, monkeypatch)
    assert client.get("/api/auth/me", headers=auth(lan)).json()["email_notifications"] is True  # mặc định bật
    _set_email(client, lan, False)
    assert client.get("/api/auth/me", headers=auth(lan)).json()["email_notifications"] is False
    # Cài đặt riêng không lộ ra danh sách thành viên mà người khác xem được
    members = client.get(f"/api/workspaces/{ws['id']}", headers=auth(nam)).json()["members"]
    assert all("email_notifications" not in m["user"] for m in members)


# ---------- F23: email "bạn được giao việc" khi đẩy lên bảng ----------


def test_push_emails_each_assignee_only_their_tasks(client, monkeypatch, outbox):
    nam, lan, _, ws, mid = _setup(client, monkeypatch)
    assert _push(client, nam, mid, ws["boards"][0]["id"]).status_code == 200
    # Chỉ Lan có tài khoản được giao ("anh" tự nhận → trống, "Duy" chưa có tài khoản → giao theo tên)
    assert [e.to for e in outbox] == ["lan@example.com"]
    e = outbox[0]
    assert "Bạn được giao 1 việc" in e.subject and "Họp tuần 1" in e.subject
    assert "Viết chương 2" in e.text and "Nguyễn Văn Nam" in e.text
    assert f"/boards/{ws['boards'][0]['id']}" in e.text


def test_no_email_when_assignee_turned_email_off(client, monkeypatch, outbox):
    nam, lan, _, ws, mid = _setup(client, monkeypatch)
    _set_email(client, lan, False)
    assert _push(client, nam, mid, ws["boards"][0]["id"]).status_code == 200
    assert outbox == []
    # Chuông trong app vẫn có
    items = client.get("/api/notifications", headers=auth(lan)).json()["items"]
    assert any(n["type"] == "task_assigned" for n in items)


# ---------- F24: chuông + email "đã hoàn thành" ----------


def test_moving_card_to_done_notifies_the_assigner(client, monkeypatch, outbox):
    nam, lan, _, ws, mid = _setup(client, monkeypatch)
    bid = ws["boards"][0]["id"]
    _push(client, nam, mid, bid)
    outbox.clear()
    card = _card(client, lan, bid, "Viết chương 2")

    r = client.post(f"/api/tasks/{card['id']}/move", json={"column_id": _done_column(client, lan, bid), "index": 0}, headers=auth(lan))
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert db.get(Task, card["id"]).completed_at is not None

    # Nam (người đẩy việc lên bảng = người giao) nhận chuông + email
    items = client.get("/api/notifications", headers=auth(nam)).json()["items"]
    done = [n for n in items if n["type"] == "task_completed"]
    assert len(done) == 1 and done[0]["payload"]["actor_name"] == "Trần Thị Lan"
    assert [e.to for e in outbox] == ["nam@example.com"]
    assert "Trần Thị Lan đã hoàn thành" in outbox[0].subject

    # Kéo ngược ra khỏi cột hoàn thành → bỏ thời điểm hoàn thành, không báo thêm
    client.post(f"/api/tasks/{card['id']}/move", json={"column_id": _todo_column(client, lan, bid), "index": 0}, headers=auth(lan))
    with SessionLocal() as db:
        assert db.get(Task, card["id"]).completed_at is None
    assert len(outbox) == 1


def test_completing_own_card_does_not_notify(client, monkeypatch, outbox):
    nam, _, _, ws, _ = _setup(client, monkeypatch)
    bid = ws["boards"][0]["id"]
    todo = _todo_column(client, nam, bid)
    card = client.post(f"/api/boards/{bid}/tasks", json={"title": "Việc của Nam", "column_id": todo}, headers=auth(nam)).json()
    client.post(f"/api/tasks/{card['id']}/move", json={"column_id": _done_column(client, nam, bid), "index": 0}, headers=auth(nam))
    items = client.get("/api/notifications", headers=auth(nam)).json()["items"]
    assert not any(n["type"] == "task_completed" for n in items)
    assert outbox == []


def test_column_marked_done_sets_completed_at(client, monkeypatch):
    nam, _, _, ws, _ = _setup(client, monkeypatch)
    bid = ws["boards"][0]["id"]
    todo = _todo_column(client, nam, bid)
    card = client.post(f"/api/boards/{bid}/tasks", json={"title": "Việc A", "column_id": todo}, headers=auth(nam)).json()
    client.patch(f"/api/columns/{todo}", json={"is_done": True}, headers=auth(nam))
    with SessionLocal() as db:
        assert db.get(Task, card["id"]).completed_at is not None
    client.patch(f"/api/columns/{todo}", json={"is_done": False}, headers=auth(nam))
    with SessionLocal() as db:
        assert db.get(Task, card["id"]).completed_at is None


# ---------- F25: email tổng kết cuối ngày ----------


def _add_task(db, board: Board, title: str, *, done: bool, due: date | None = None, completed_today: bool = False,
              assignee_name: str | None = None):
    col = next(c for c in db.query(BoardColumn).filter_by(board_id=board.id).all() if c.is_done == done)
    t = Task(board_id=board.id, column_id=col.id, title=title, due_date=due, assignee_name=assignee_name, position=0,
             completed_at=datetime.now(timezone.utc) if completed_today else None)
    db.add(t)
    db.commit()
    return t


def test_digest_reports_done_open_and_overdue(client, monkeypatch):
    nam, _, _, ws, _ = _setup(client, monkeypatch)
    today = date.today()
    with SessionLocal() as db:
        board = db.get(Board, ws["boards"][0]["id"])
        _add_task(db, board, "Nộp chương 1", done=True, completed_today=True, assignee_name="Lan")
        _add_task(db, board, "Làm slide", done=False, due=today - timedelta(days=2), assignee_name="Duy")
        email = digest_service.build_digest(db, db.get(Workspace, ws["id"]), today)
    assert email is not None and email.to == "nam@example.com"
    assert "1 xong · 1 quá hạn" in email.subject
    assert "Nộp chương 1 (Lan)" in email.text and "Duy: 1 việc trễ" in email.text and "Làm slide" in email.text


def test_digest_skipped_on_quiet_day_or_when_owner_opted_out(client, monkeypatch):
    nam, _, _, ws, _ = _setup(client, monkeypatch)
    tomorrow = date.today() + timedelta(days=1)  # các việc của _setup tạo hôm nay → ngày mai không có gì mới
    with SessionLocal() as db:
        assert digest_service.build_digest(db, db.get(Workspace, ws["id"]), tomorrow) is None
    with SessionLocal() as db:
        _add_task(db, db.get(Board, ws["boards"][0]["id"]), "Việc mới", done=False)
        db.get(User, nam["_user"]["id"]).email_notifications = False
        db.commit()
        assert digest_service.build_digest(db, db.get(Workspace, ws["id"]), date.today()) is None


class FakeRedis:
    def __init__(self):
        self.keys: set[str] = set()

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.keys:
            return None
        self.keys.add(key)
        return True

    def delete(self, key):
        self.keys.discard(key)


def test_digest_runs_once_per_day_after_the_hour(monkeypatch):
    runs: list[date] = []
    monkeypatch.setattr(digest_service, "send_daily_digests", lambda day: runs.append(day) or 0)
    r = FakeRedis()
    assert digest_service.run_if_due(r, datetime(2026, 12, 2, 17, 59)) is False  # chưa tới 18:00
    assert digest_service.run_if_due(r, datetime(2026, 12, 2, 18, 0)) is True
    assert digest_service.run_if_due(r, datetime(2026, 12, 2, 21, 30)) is False  # hôm nay đã gửi
    assert digest_service.run_if_due(r, datetime(2026, 12, 3, 18, 5)) is True  # ngày mới
    assert runs == [date(2026, 12, 2), date(2026, 12, 3)]


def test_digest_is_retried_next_minute_when_the_database_fails(monkeypatch):
    """A3 (28/12): CSDL lỗi đúng lúc gửi → nhả khóa, phút sau gửi lại (trước đó nhóm mất tổng kết cả ngày)."""
    calls: list[date] = []

    def flaky(day):
        calls.append(day)
        if len(calls) == 1:
            raise RuntimeError("CSDL tạm lỗi")
        return 0

    monkeypatch.setattr(digest_service, "send_daily_digests", flaky)
    r = FakeRedis()
    with pytest.raises(RuntimeError):  # lỗi vẫn bay ra để `digest_watcher` ghi log
        digest_service.run_if_due(r, datetime(2026, 12, 2, 18, 0))
    assert r.keys == set()  # khóa đã được nhả
    assert digest_service.run_if_due(r, datetime(2026, 12, 2, 18, 1)) is True  # phút sau gửi lại được
    assert digest_service.run_if_due(r, datetime(2026, 12, 2, 18, 2)) is False  # gửi xong rồi thì không gửi nữa
    assert len(calls) == 2


def test_digest_keeps_original_error_when_redis_cannot_release_the_lock(monkeypatch):
    class BrokenRedis(FakeRedis):
        def delete(self, key):
            raise ConnectionError("Redis cũng lỗi")

    def boom(day):
        raise RuntimeError("CSDL tạm lỗi")

    monkeypatch.setattr(digest_service, "send_daily_digests", boom)
    with pytest.raises(RuntimeError, match="CSDL tạm lỗi"):
        digest_service.run_if_due(BrokenRedis(), datetime(2026, 12, 2, 18, 0))


# ---------- Hạ tầng email ----------


def test_email_is_skipped_without_smtp_config(monkeypatch):
    monkeypatch.setattr(email_service, "smtp_configured", lambda: False)
    e = email_service.Email(1, "a@example.com", "Thử", "chữ", "<p>chữ</p>")
    assert email_service.send_email(e) is False  # không lỗi, chỉ ghi log


@pytest.fixture
def fake_smtp(monkeypatch):
    """Máy chủ email giả: ghi lại email "đã gửi", không kết nối ra ngoài."""
    delivered: list = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            pass

        def login(self, user, password):
            pass

        def send_message(self, msg):
            delivered.append(msg)

    monkeypatch.setattr(email_service.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(
        email_service, "get_settings", lambda: Settings(SMTP_USER="bot@example.com", SMTP_PASSWORD="mat-khau-gia")
    )
    return delivered


def test_email_subject_with_line_break_is_still_sent(fake_smtp):
    """A4 (28/12): tên việc / tên nhóm có dấu xuống dòng không được làm hỏng email."""
    e = email_service.Email(1, "a@example.com", "[MeetFlow] Việc mới:\nNộp\r\n  chương 1", "chữ", "<p>chữ</p>")
    assert email_service.send_email(e) is True
    assert fake_smtp[0]["Subject"] == "[MeetFlow] Việc mới: Nộp chương 1"


def test_one_broken_email_does_not_stop_the_rest_of_the_batch(fake_smtp):
    """A4 (28/12): một email hỏng (ở đây: địa chỉ nhận có dấu xuống dòng) chỉ bị bỏ qua, email sau vẫn được gửi."""
    broken = email_service.Email(1, "a@example.com\nBcc: x@example.com", "Thử 1", "chữ", "<p>chữ</p>")
    good = email_service.Email(2, "b@example.com", "Thử 2", "chữ", "<p>chữ</p>")
    assert email_service.send_email(broken) is False  # không ném lỗi ra ngoài
    email_service.send_all([broken, good])
    assert [m["To"] for m in fake_smtp] == ["b@example.com"]


def test_email_html_escapes_task_titles():
    _, html_body = email_service.render("Tiêu đề", "Mở đầu", ['<script>alert("x")</script>'], "Mở", "https://x/?a=1&b=2")
    assert "<script>" not in html_body and "&lt;script&gt;" in html_body
    assert 'href="https://x/?a=1&amp;b=2"' in html_body


def test_app_url_prefers_public_origin():
    s = Settings(CORS_ORIGINS="http://localhost:5173,https://abc.ngrok-free.dev", APP_URL="")
    assert s.app_url == "https://abc.ngrok-free.dev"
    assert Settings(CORS_ORIGINS="http://localhost:5173", APP_URL="").app_url == "http://localhost:5173"
    assert Settings(APP_URL="https://my.site").app_url == "https://my.site"
