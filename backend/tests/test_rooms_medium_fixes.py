"""Test các lỗi Medium & Low ở phần phòng họp, cuộc họp, LiveKit và worker:
#28, #29 (draft), #30, #31, #33 (update_draft names_updated), #39.1, #39.2, #39.3.
"""

import asyncio
import io
import logging
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

from app.api.routes import meetings as meetings_route
from app.api.routes import rooms as rooms_route
from app.core import livekit as lk
from app.core.database import SessionLocal
from app.core.realtime import workspace_room
from app.models import Meeting, MeetingRoom, MeetingStatus, MeetingTrack, Notification, RoomStatus, WorkspaceMember
from app.services import meeting_service, room_service
from app.workers import worker as worker_mod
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
    queued = {"meetings": [], "late": [], "summaries": []}

    def fake_enqueue(meeting):
        queued["meetings"].append(meeting.id)
        meeting.status, meeting.progress, meeting.error, meeting.status_note = MeetingStatus.QUEUED, 0, None, None

    def fake_summarize(meeting):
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


def _setup_drafts(client, monkeypatch):
    nam = register(client, "nam@example.com", "Nguyễn Văn Nam")
    lan = register(client, "lan@example.com", "Trần Thị Lan")
    ws = client.post("/api/workspaces", json={"name": "Nhóm KLTN"}, headers=auth(nam)).json()
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(lan))
    r = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp tuần 1", "meeting_date": "2026-11-16", "text": TRANSCRIPT},
        headers=auth(lan),
    )
    mid = r.json()["id"]
    _run_job(monkeypatch, mid, FakeLLM())
    return nam, lan, ws, mid


# ---------- Bug #28: retry_meeting & try_finalize ----------


def test_retry_online_meeting_while_uploaded_is_rejected_409(client, fake_livekit, fake_queue):
    nam, lan, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    _record(client, nam, code, "0|2|Chào mọi người.")
    lan_track = _record(client, lan, code, "3|5|Em chào anh.", finish=False)

    mid = client.post(f"/api/rooms/{code}/end", headers=auth(nam)).json()["meeting_id"]
    assert fake_queue["meetings"] == []

    # Cuộc họp online đang ở trạng thái uploaded (chờ Lan gửi nốt) → phải từ chối 409
    r = client.post(f"/api/meetings/{mid}/retry", headers=auth(nam))
    assert r.status_code == 409
    assert fake_queue["meetings"] == []
    assert client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()["status"] == MeetingStatus.UPLOADED

    # Sau khi Lan gửi xong → chốt vào hàng đợi; nếu về sau failed thì retry hoạt động bình thường
    assert client.post(f"/api/room-tracks/{lan_track}/finish", headers=auth(lan)).status_code == 200
    assert fake_queue["meetings"] == [mid]
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        m.status = MeetingStatus.FAILED
        db.commit()

    r2 = client.post(f"/api/meetings/{mid}/retry", headers=auth(nam))
    assert r2.status_code == 200 and r2.json()["status"] == MeetingStatus.QUEUED
    assert fake_queue["meetings"] == [mid, mid]


def test_retry_online_uploaded_without_any_audio_yet_still_returns_409(client, fake_livekit, fake_queue):
    nam, lan, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    # Mở track nhưng chưa kịp gửi byte nào
    assert client.post(f"/api/rooms/{code}/tracks", json={"mime": "audio/webm"}, headers=auth(lan)).status_code == 201
    mid = client.post(f"/api/rooms/{code}/end", headers=auth(nam)).json()["meeting_id"]

    r = client.post(f"/api/meetings/{mid}/retry", headers=auth(nam))
    assert r.status_code == 409
    assert fake_queue["meetings"] == []


def test_try_finalize_guards_against_reenqueuing_non_uploaded_meeting(client, fake_livekit, fake_queue):
    nam, lan, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    _record(client, nam, code, "0|2|Chào mọi người.")
    _record(client, lan, code, "3|5|Em chào anh.", finish=False)
    mid = client.post(f"/api/rooms/{code}/end", headers=auth(nam)).json()["meeting_id"]

    with SessionLocal() as db:
        room = db.query(MeetingRoom).one()
        meeting = db.get(Meeting, mid)
        meeting.status = MeetingStatus.TRANSCRIBED
        for t in room.tracks:
            t.finished = True
        db.commit()

        assert room_service.try_finalize(db, room) is True
        db.commit()
        db.refresh(room)
        db.refresh(meeting)
        assert room.finalized is True
        assert meeting.status == MeetingStatus.TRANSCRIBED
        assert fake_queue["meetings"] == []
        # Gọi lại không làm gì nữa
        assert room_service.try_finalize(db, room) is False


# ---------- Bug #29 (draft part) & #33 (names_updated on update_draft) ----------


def test_update_draft_clearing_one_assignee_field_preserves_the_other(client, monkeypatch):
    nam, lan, ws, mid = _setup_drafts(client, monkeypatch)
    d = client.get(f"/api/meetings/{mid}", headers=auth(lan)).json()
    t_lan, t_self, t_duy = d["extracted_tasks"]
    lan_id, nam_id = lan["_user"]["id"], nam["_user"]["id"]
    url = "/api/extracted-tasks/{}"

    # 1. Draft đang có assignee_id (Lan): gửi assignee_name rỗng / None KHÔNG được xóa assignee_id
    for payload in ({"assignee_name": ""}, {"assignee_name": "   "}, {"assignee_name": None}):
        res = client.patch(url.format(t_lan["id"]), json=payload, headers=auth(lan))
        assert res.status_code == 200, res.text
        row = res.json()["extracted_tasks"][0]
        assert row["assignee"]["id"] == lan_id and row["assignee_name"] is None

    # 2. Draft đang có assignee_name ("Duy"): gửi assignee_id=None KHÔNG được xóa assignee_name
    res = client.patch(url.format(t_duy["id"]), json={"assignee_id": None}, headers=auth(lan))
    assert res.status_code == 200, res.text
    row = res.json()["extracted_tasks"][2]
    assert row["assignee"] is None and row["assignee_name"] == "Duy"

    # 3. Gửi cả assignee_id (non-null) và assignee_name → ưu tiên assignee_id, xóa assignee_name
    res = client.patch(
        url.format(t_duy["id"]),
        json={"assignee_id": nam_id, "assignee_name": "Tên bị bỏ qua"},
        headers=auth(lan),
    )
    assert res.status_code == 200, res.text
    row = res.json()["extracted_tasks"][2]
    assert row["assignee"]["id"] == nam_id and row["assignee_name"] is None and row["assignee_match"] == "manual"

    # 4. Đặt assignee_name khác rỗng sẽ xóa assignee_id
    res = client.patch(url.format(t_duy["id"]), json={"assignee_name": "  Hùng  "}, headers=auth(lan))
    assert res.status_code == 200, res.text
    row = res.json()["extracted_tasks"][2]
    assert row["assignee"] is None and row["assignee_name"] == "Hùng"

    # 5. Xóa trắng assignee_name bằng "" → bỏ assignee_name
    res = client.patch(url.format(t_duy["id"]), json={"assignee_name": ""}, headers=auth(lan))
    assert res.status_code == 200, res.text
    row = res.json()["extracted_tasks"][2]
    assert row["assignee"] is None and row["assignee_name"] is None

    # 6. Xóa assignee_id tường minh bằng {"assignee_id": None}
    res = client.patch(url.format(t_lan["id"]), json={"assignee_id": None}, headers=auth(lan))
    assert res.status_code == 200, res.text
    row = res.json()["extracted_tasks"][0]
    assert row["assignee"] is None and row["assignee_name"] is None


def test_update_draft_publishes_names_updated_when_assignee_name_changes(client, monkeypatch):
    nam, lan, ws, mid = _setup_drafts(client, monkeypatch)
    t_lan, t_self, t_duy = client.get(f"/api/meetings/{mid}", headers=auth(lan)).json()["extracted_tasks"]
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(meetings_route, "publish_event", lambda room, payload: events.append((room, payload)))
    expected_room = workspace_room(ws["id"])
    url = "/api/extracted-tasks/{}"

    # Đổi tiêu đề / chọn tài khoản khi cả trước và sau assignee_name đều None → không bắn names_updated
    client.patch(url.format(t_lan["id"]), json={"title": "Viết chương 2 (sửa)"}, headers=auth(lan))
    client.patch(url.format(t_lan["id"]), json={"assignee_id": nam["_user"]["id"]}, headers=auth(lan))
    client.patch(url.format(t_lan["id"]), json={"assignee_name": ""}, headers=auth(lan))
    assert events == []

    # Gán tên chữ mới → bắn names_updated
    client.patch(url.format(t_self["id"]), json={"assignee_name": "Su"}, headers=auth(lan))
    assert events == [(expected_room, {"type": "names_updated"})]

    # Gửi lại đúng tên chữ cũ → không bắn thêm
    events.clear()
    client.patch(url.format(t_self["id"]), json={"assignee_name": "Su"}, headers=auth(lan))
    assert events == []

    # Đổi tên chữ "Su" → "Minh Anh" → bắn names_updated
    client.patch(url.format(t_self["id"]), json={"assignee_name": "Minh Anh"}, headers=auth(lan))
    assert events == [(expected_room, {"type": "names_updated"})]

    # Đổi từ tên chữ "Duy" sang tài khoản Nam (assignee_name đổi sang None) → bắn names_updated
    events.clear()
    client.patch(url.format(t_duy["id"]), json={"assignee_id": nam["_user"]["id"]}, headers=auth(lan))
    assert events == [(expected_room, {"type": "names_updated"})]

    # Xóa tên chữ "Minh Anh" về rỗng → bắn names_updated
    events.clear()
    client.patch(url.format(t_self["id"]), json={"assignee_name": ""}, headers=auth(lan))
    assert events == [(expected_room, {"type": "names_updated"})]


# ---------- Bug #30: upload_chunk (Content-Length, streaming limit, non-blocking, truncate on DB error) ----------


def test_upload_chunk_invalid_content_length_and_streaming_limit(client, fake_livekit, monkeypatch):
    nam, _, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    tid = client.post(f"/api/rooms/{code}/tracks", json={"mime": "audio/webm"}, headers=auth(nam)).json()["track_id"]

    with SessionLocal() as db:
        from app.models import User

        user_obj = db.get(User, nam["_user"]["id"])

    # 1. Header Content-Length không phải số hoặc âm → 400 (không phải 500)
    class FakeRequest:
        def __init__(self, headers: dict[str, str], parts: list[bytes]):
            self.headers = headers
            self._parts = parts
            self.consumed = 0

        async def stream(self):
            for p in self._parts:
                self.consumed += 1
                yield p

    for bad_cl in ("abc", "-5", "12.5", ""):
        req = FakeRequest({"content-length": bad_cl}, [b"AAAA"])
        with pytest.raises(HTTPException) as exc:
            asyncio.run(rooms_route.upload_chunk(tid, 0, req, user_obj))
        assert exc.value.status_code == 400
        assert req.consumed == 0

    # 2. Streaming chunked không có Content-Length vượt MAX_CHUNK_BYTES → chặn ngay giữa luồng, trả 413
    monkeypatch.setattr(room_service, "MAX_CHUNK_BYTES", 10)
    req_over = FakeRequest({}, [b"123456", b"78901", b"should_not_be_read"])
    with pytest.raises(HTTPException) as exc:
        asyncio.run(rooms_route.upload_chunk(tid, 0, req_over, user_obj))
    assert exc.value.status_code == 413
    assert req_over.consumed == 2  # dừng ngay khi vượt quá, không đọc khúc thứ 3 vào RAM

    # 3. Upload chunked hợp lệ qua HTTP TestClient (không có Content-Length) → thành công
    def body_gen():
        yield b"AAAA"
        yield b"BBBB"

    r = client.put(f"/api/room-tracks/{tid}/chunks/0", content=body_gen(), headers=auth(nam))
    assert r.status_code == 200 and r.json()["next_seq"] == 1
    with SessionLocal() as db:
        t = db.get(MeetingTrack, tid)
        assert t.size == 8 and room_service.track_abspath(t).read_bytes() == b"AAAABBBB"


def test_upload_chunk_offloads_blocking_work_off_event_loop(client, fake_livekit, monkeypatch):
    nam, _, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    tid = client.post(f"/api/rooms/{code}/tracks", json={"mime": "audio/webm"}, headers=auth(nam)).json()["track_id"]

    with SessionLocal() as db:
        from app.models import User

        user_obj = db.get(User, nam["_user"]["id"])

    orig_append = room_service.append_chunk
    observed_threads: list[int] = []

    def spy_append(db, track_id, user, seq, data):
        observed_threads.append(threading.get_ident())
        return orig_append(db, track_id, user, seq, data)

    monkeypatch.setattr(room_service, "append_chunk", spy_append)

    class SimpleReq:
        headers = {"content-length": "4"}

        async def stream(self):
            yield b"TEST"

    loop_thread_id: list[int] = []

    async def run():
        loop_thread_id.append(threading.get_ident())
        return await rooms_route.upload_chunk(tid, 0, SimpleReq(), user_obj)

    out = asyncio.run(run())
    assert out.next_seq == 1
    assert len(observed_threads) == 1
    assert observed_threads[0] != loop_thread_id[0]  # chạy ở luồng riêng, không chặn event loop


def test_append_chunk_truncates_file_on_commit_failure_and_retry_is_clean(client, fake_livekit):
    nam, _, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    tid = client.post(f"/api/rooms/{code}/tracks", json={"mime": "audio/webm"}, headers=auth(nam)).json()["track_id"]

    # Trường hợp 1: lỗi commit ngay từ khúc 0 (orig_size == 0) → cắt file về 0 byte
    with SessionLocal() as db:
        from app.models import User

        user_obj = db.get(User, nam["_user"]["id"])
        orig_commit = db.commit

        def fail_commit():
            raise OperationalError("COMMIT", {}, Exception("connection lost"))

        db.commit = fail_commit  # type: ignore[method-assign]
        with pytest.raises(OperationalError):
            room_service.append_chunk(db, tid, user_obj, 0, b"AAAA")
        db.commit = orig_commit  # type: ignore[method-assign]

    with SessionLocal() as db:
        t = db.get(MeetingTrack, tid)
        assert t.next_seq == 0 and t.size == 0
        assert room_service.track_abspath(t).read_bytes() == b""

    # Gửi lại khúc 0 thành công
    r0 = client.put(f"/api/room-tracks/{tid}/chunks/0", content=b"AAAA", headers=auth(nam))
    assert r0.status_code == 200 and r0.json()["next_seq"] == 1

    # Trường hợp 2: lỗi commit ở khúc 1 (orig_size == 4) → cắt file về đúng 4 byte "AAAA"
    with SessionLocal() as db:
        from app.models import User

        user_obj = db.get(User, nam["_user"]["id"])

        def fail_commit():
            raise OperationalError("COMMIT", {}, Exception("disk full / deadlock"))

        db.commit = fail_commit  # type: ignore[method-assign]
        with pytest.raises(OperationalError):
            room_service.append_chunk(db, tid, user_obj, 1, b"BBBB")

    with SessionLocal() as db:
        t = db.get(MeetingTrack, tid)
        assert t.next_seq == 1 and t.size == 4
        assert room_service.track_abspath(t).read_bytes() == b"AAAA"

    # Gửi lại khúc 1 → file cuối cùng chính xác là b"AAAABBBB" (không bị nối đúp b"AAAABBBBBBBB")
    r1 = client.put(f"/api/room-tracks/{tid}/chunks/1", content=b"BBBB", headers=auth(nam))
    assert r1.status_code == 200 and r1.json()["next_seq"] == 2
    with SessionLocal() as db:
        t = db.get(MeetingTrack, tid)
        assert t.size == 8 and room_service.track_abspath(t).read_bytes() == b"AAAABBBB"


# ---------- Bug #31: LiveKitAPI._reset_client thread safety ----------


def test_livekit_reset_client_does_not_close_old_client_for_concurrent_threads(monkeypatch):
    api = lk.LiveKitAPI()
    both_entered = threading.Barrier(2)
    reset_done = threading.Event()
    observed_closed_during_b: list[bool] = []
    client_seq = {"n": 0}

    class FakeResp:
        def __init__(self, payload: dict):
            self.status_code = 200
            self.content = b"{}"
            self.text = "{}"
            self._payload = payload

        def json(self):
            return self._payload

    class ControlledClient:
        def __init__(self, idx: int):
            self.idx = idx
            self.is_closed = False

        def close(self):
            self.is_closed = True

        def post(self, url, json=None, headers=None):
            if self.is_closed:
                raise RuntimeError("Cannot send a request, as the client has been closed.")
            if self.idx == 1:
                both_entered.wait(timeout=5)
                if json.get("room") == "thread-a":
                    raise httpx.ConnectError("stale socket")
                # Thread B chờ Thread A reset xong rồi kiểm tra client cũ chưa bị đóng sớm
                assert reset_done.wait(timeout=5)
                observed_closed_during_b.append(self.is_closed)
                if self.is_closed:
                    raise RuntimeError("Cannot send a request, as the client has been closed.")
                return FakeResp({"from": "c1-thread-b"})
            return FakeResp({"from": f"c{self.idx}"})

    created: list[ControlledClient] = []

    def build():
        client_seq["n"] += 1
        c = ControlledClient(client_seq["n"])
        created.append(c)
        return c

    monkeypatch.setattr(api, "_build_client", build)
    orig_reset = api._reset_client

    def tracked_reset(failed):
        res = orig_reset(failed)
        reset_done.set()
        return res

    monkeypatch.setattr(api, "_reset_client", tracked_reset)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            fa = pool.submit(api._call, "ListParticipants", {"room": "thread-a"}, "thread-a")
            fb = pool.submit(api._call, "ListParticipants", {"room": "thread-b"}, "thread-b")
            res_a = fa.result(timeout=5)
            res_b = fb.result(timeout=5)

        assert res_a == {"from": "c2"}
        assert res_b == {"from": "c1-thread-b"}
        # Trong lúc luồng B vẫn đang chạy, c1 KHÔNG bị đóng sớm
        assert observed_closed_during_b == [False]
        # Sau khi luồng B xong, c1 mới được đóng gọn (không rò rỉ socket)
        assert len(created) == 2
        assert created[0].is_closed is True
        assert created[1].is_closed is False
    finally:
        api.close()


def test_livekit_call_recovers_if_client_was_closed_concurrently(monkeypatch):
    api = lk.LiveKitAPI()
    fresh_client = httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"participants": []}))
    )
    try:
        closed_client = httpx.Client()
        closed_client.close()
        monkeypatch.setattr(api, "_build_client", lambda: fresh_client)
        # Giả lập luồng khác đóng client ngay trước client.post()
        monkeypatch.setattr(api, "_acquire_client", lambda: closed_client)

        # Với retry=True: _call bắt RuntimeError, tạo client mới và thử lại thành công
        # Sau lần đầu fail, lần acquire thứ 2 trả về fresh_client
        acquires = iter([closed_client, fresh_client])
        monkeypatch.setattr(api, "_acquire_client", lambda: next(acquires))
        data = api._call("ListParticipants", {"room": "demo"}, room="demo")
        assert data == {"participants": []}

        # Với retry=False: _call bọc RuntimeError thành LiveKitError (không văng 500 RuntimeError)
        monkeypatch.setattr(api, "_acquire_client", lambda: closed_client)
        with pytest.raises(lk.LiveKitError):
            api._call("ListParticipants", {"room": "demo"}, room="demo", retry=False)
    finally:
        fresh_client.close()
        api.close()


# ---------- Bug #39.1: worker UTF-8 stderr reconfiguration ----------


def test_worker_configures_both_stdout_and_stderr_utf8_safely(monkeypatch):
    calls: list[tuple[str, str | None]] = []

    class DummyStream:
        def __init__(self, name: str):
            self.name = name

        def reconfigure(self, *, encoding: str | None = None):
            calls.append((self.name, encoding))

    monkeypatch.setattr(sys, "stdout", DummyStream("stdout"))
    monkeypatch.setattr(sys, "stderr", DummyStream("stderr"))
    worker_mod._configure_stdio_utf8()
    assert calls == [("stdout", "utf-8"), ("stderr", "utf-8")]

    # Stream không có phương thức reconfigure (StringIO / None) → không crash AttributeError
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "stderr", None)
    worker_mod._configure_stdio_utf8()

    # Kiểm tra main() gọi reconfigure TRƯỚC logging.basicConfig
    order: list[str] = []

    class TrackedStream:
        def __init__(self, name: str):
            self.name = name

        def reconfigure(self, *, encoding: str | None = None):
            order.append(f"reconfigure:{self.name}:{encoding}")

    class DummyWorker:
        def __init__(self, queues, connection):
            pass

        def work(self, with_scheduler=False):
            order.append("work")

    monkeypatch.setattr(sys, "stdout", TrackedStream("stdout"))
    monkeypatch.setattr(sys, "stderr", TrackedStream("stderr"))
    monkeypatch.setattr(logging, "basicConfig", lambda **kw: order.append("basicConfig"))
    monkeypatch.setattr(worker_mod, "WindowsSimpleWorker", DummyWorker)

    class DummySTT:
        name = "dummy"

    import app.ai.stt as stt_mod

    monkeypatch.setattr(stt_mod, "get_stt_provider", lambda: DummySTT())
    worker_mod.main()
    assert order[:3] == ["reconfigure:stdout:utf-8", "reconfigure:stderr:utf-8", "basicConfig"]
    assert order[-1] == "work"


# ---------- Bug #39.2: try_finalize marks room finalized when meeting deleted ----------


def test_reconcile_finalizes_ended_room_whose_meeting_was_deleted(client, fake_livekit, fake_queue):
    nam, lan, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    _record(client, nam, code, "0|2|Chào mọi người.")
    _record(client, lan, code, "3|5|Em chào anh.", finish=False)

    mid = client.post(f"/api/rooms/{code}/end", headers=auth(nam)).json()["meeting_id"]
    # Xóa cuộc họp trong lúc phòng đang chờ ghi âm → DB đặt meeting_rooms.meeting_id = NULL
    assert client.delete(f"/api/meetings/{mid}", headers=auth(nam)).status_code == 204

    with SessionLocal() as db:
        room = db.query(MeetingRoom).one()
        assert room.status == RoomStatus.ENDED and room.meeting_id is None and room.finalized is False

        # reconcile phải đánh dấu finalized = True ngay (không quét mãi mỗi 5 giây)
        room_service.reconcile(db)
        db.refresh(room)
        assert room.finalized is True
        assert fake_queue["meetings"] == []

        # Lần gọi try_finalize kế tiếp trả về False
        assert room_service.try_finalize(db, room) is False


# ---------- Bug #39.3: join_room concurrent IntegrityError ----------


def test_join_room_handles_concurrent_duplicate_member_integrity_error(client, fake_livekit, monkeypatch):
    nam, _, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    minh = register(client, "minh@example.com", "Lê Văn Minh")
    minh_id = minh["_user"]["id"]

    # Tạo thêm thông báo lời mời pending để kiểm tra nhánh cập nhật thông báo trong savepoint
    with SessionLocal() as db:
        db.add(
            Notification(
                user_id=minh_id,
                type="workspace_invite",
                payload={"workspace_id": ws["id"], "status": "pending"},
            )
        )
        db.commit()

    # Mô phỏng race condition chắc chắn: is_member trả về False trong khi 1 request song song
    # đã kịp chèn WorkspaceMember vào PostgreSQL trước khi join_room flush → gây UniqueViolation thật
    orig_is_member = room_service.is_member
    raced = {"done": False}

    def racing_is_member(db, workspace_id, user_id):
        if not raced["done"] and user_id == minh_id:
            raced["done"] = True
            with SessionLocal() as other_db:
                other_db.add(WorkspaceMember(workspace_id=workspace_id, user_id=user_id, role="member", nicknames=[]))
                other_db.commit()
            return False
        return orig_is_member(db, workspace_id, user_id)

    monkeypatch.setattr(room_service, "is_member", racing_is_member)

    r = client.post(f"/api/rooms/{code}/join", headers=auth(minh))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["joined_workspace"] is False
    assert body["room"]["is_member"] is True
    assert body["token"]


def test_join_room_parallel_requests_from_outsider_both_return_200(client, fake_livekit):
    nam, _, ws = _setup_room(client)
    code = _open(client, nam, ws)["code"]
    hoa = register(client, "hoa@example.com", "Phạm Thị Hoa")

    barrier = threading.Barrier(2)

    def do_join():
        barrier.wait()
        return client.post(f"/api/rooms/{code}/join", headers=auth(hoa))

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(do_join)
        f2 = pool.submit(do_join)
        r1, r2 = f1.result(), f2.result()

    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    assert sum(1 for r in (r1, r2) if r.json()["joined_workspace"]) == 1
    assert r1.json()["room"]["is_member"] is True and r2.json()["room"]["is_member"] is True
