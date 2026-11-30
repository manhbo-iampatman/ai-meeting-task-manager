"""Test cho các bản sửa lỗi Trung bình & Nhẹ phần backend core (#25, #29 tasks, #33, #34, #39.4)."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from app.core import google_auth, livekit as lk, realtime as rt
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.main import app
from app.models import MeetingRoom, MeetingStatus, Notification, RoomStatus
from app.services import meeting_service as msvc
from tests.conftest import auth, register
from tests.test_summarize import LLM_ANSWER, TRANSCRIPT, FakeLLM, _run_job


def _setup_workspace(client: TestClient, email: str = "owner@example.com", name: str = "Trưởng Nhóm"):
    owner = register(client, email, name)
    ws = client.post("/api/workspaces", json={"name": "Nhóm KLTN"}, headers=auth(owner)).json()
    board_id = ws["boards"][0]["id"]
    board = client.get(f"/api/boards/{board_id}", headers=auth(owner)).json()
    return owner, ws, board


# ---------- Bug #25: undo claim hoàn tác cả ExtractedTask đã ACCEPTED ----------


def test_undo_claim_reverts_accepted_extracted_task(client, monkeypatch):
    def fake_summarize(meeting):
        meeting.status, meeting.progress, meeting.error = MeetingStatus.SUMMARIZING, 0, None

    monkeypatch.setattr(msvc, "enqueue_summarization", fake_summarize)

    nam = register(client, "nam@example.com", "Nguyễn Văn Nam")
    minh = register(client, "minh@example.com", "Lê Quang Minh")
    ws = client.post("/api/workspaces", json={"name": "Nhóm KLTN"}, headers=auth(nam)).json()
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(minh))

    mid = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp tuần 1", "meeting_date": "2026-11-16", "text": TRANSCRIPT},
        headers=auth(nam),
    ).json()["id"]
    answer = {
        "summary": LLM_ANSWER["summary"],
        "action_items": [
            {"task": "Làm poster", "assignees": ["Su"], "due": "", "priority": "medium", "evidence": ""}
        ],
    }
    _run_job(monkeypatch, mid, FakeLLM(answer))

    # Minh nhận tên "Su" khi đầu việc vẫn còn là nháp
    claim = client.post(
        f"/api/workspaces/{ws['id']}/pending-names/claim", json={"key": "su"}, headers=auth(minh)
    ).json()
    assert claim["draft_count"] == 1

    # Đẩy lên bảng → ExtractedTask chuyển sang status == "accepted" với assignee_id == Minh
    board_id = ws["boards"][0]["id"]
    pushed = client.post(f"/api/meetings/{mid}/push", json={"board_id": board_id}, headers=auth(nam)).json()
    draft_after_push = pushed["extracted_tasks"][0]
    assert draft_after_push["status"] == "accepted"
    assert draft_after_push["assignee"]["email"] == "minh@example.com"

    # Trưởng nhóm hoàn tác → cả thẻ trên bảng lẫn ExtractedTask đã ACCEPTED đều quay lại tên chữ "Su"
    r_undo = client.post(f"/api/name-claims/{claim['id']}/undo", headers=auth(nam))
    assert r_undo.status_code == 200

    board = client.get(f"/api/boards/{board_id}", headers=auth(nam)).json()
    card = board["columns"][0]["tasks"][0]
    assert card["assignee"] is None and card["assignee_name"] == "Su"

    meeting_after = client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()
    draft_after_undo = meeting_after["extracted_tasks"][0]
    assert draft_after_undo["status"] == "accepted"
    assert draft_after_undo["assignee"] is None
    assert draft_after_undo["assignee_name"] == "Su"
    assert draft_after_undo["assignee_match"] == "none"


# ---------- Bug #29: thứ tự ưu tiên assignee_id > assignee_name ở update_task ----------


def test_update_task_assignee_id_takes_precedence_over_assignee_name(client):
    owner, ws, board = _setup_workspace(client)
    lan = register(client, "lan@example.com", "Trần Thị Lan")
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(lan))
    col_id = board["columns"][0]["id"]

    t = client.post(
        f"/api/boards/{board['id']}/tasks",
        json={"column_id": col_id, "title": "Làm slide", "assignee_name": "Su"},
        headers=auth(owner),
    ).json()
    assert t["assignee"] is None and t["assignee_name"] == "Su"

    # Gửi đồng thời assignee_id (non-null) và assignee_name → assignee_id thắng, xóa assignee_name
    r = client.patch(
        f"/api/tasks/{t['id']}",
        json={"assignee_id": lan["_user"]["id"], "assignee_name": "Su"},
        headers=auth(owner),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["assignee"]["id"] == lan["_user"]["id"]
    assert body["assignee_name"] is None

    # Chỉ xóa assignee_name rỗng không được xóa nhầm assignee_id đang có
    r2 = client.patch(f"/api/tasks/{t['id']}", json={"assignee_name": ""}, headers=auth(owner))
    assert r2.status_code == 200
    assert r2.json()["assignee"]["id"] == lan["_user"]["id"]
    assert r2.json()["assignee_name"] is None

    # Gửi assignee_id=None cùng assignee_name="Hùng" → chuyển sang tên chữ
    r3 = client.patch(
        f"/api/tasks/{t['id']}",
        json={"assignee_id": None, "assignee_name": "  Hùng  "},
        headers=auth(owner),
    )
    assert r3.status_code == 200
    assert r3.json()["assignee"] is None
    assert r3.json()["assignee_name"] == "Hùng"


# ---------- Bug #33: cleanup delete_workspace, events remove_member/delete_board/delete_column, realtime ----------


def test_delete_workspace_cleans_audio_tracks_and_closes_livekit_rooms(client, monkeypatch):
    deleted_lk_rooms: list[str] = []
    fail_delete = [False]

    class FakeLK:
        def create_room(self, name, metadata):
            pass

        def participant_ids(self, name):
            return []

        def set_metadata(self, name, metadata):
            pass

        def delete_room(self, name):
            deleted_lk_rooms.append(name)
            if fail_delete[0]:
                raise lk.LiveKitError("LiveKit down")

    monkeypatch.setattr(lk, "get_livekit", lambda: FakeLK())
    monkeypatch.setattr(msvc, "enqueue_transcription", lambda m: None)

    for should_fail_lk in (False, True):
        deleted_lk_rooms.clear()
        fail_delete[0] = should_fail_lk
        owner, ws, _ = _setup_workspace(client, f"w{should_fail_lk}@example.com")
        ws_id = ws["id"]

        # 1. Tạo cuộc họp audio có file trên đĩa
        r_m = client.post(
            f"/api/workspaces/{ws_id}/meetings",
            data={"title": "Audio 1", "meeting_date": "2026-11-16"},
            files={"file": ("test.mp3", b"fake-mp3-data", "audio/mpeg")},
            headers=auth(owner),
        )
        assert r_m.status_code == 201
        audio_file = msvc.upload_root() / "meetings" / str(ws_id) / f"{r_m.json()['id']}.mp3"
        assert audio_file.exists()

        # 2. Mở phòng LiveKit đang hoạt động + tạo track ghi âm trên đĩa
        r_room = client.post(f"/api/workspaces/{ws_id}/room", json={"title": "Phòng 1"}, headers=auth(owner))
        assert r_room.status_code == 200
        open_code = r_room.json()["code"]
        assert client.post(f"/api/rooms/{open_code}/recording/start", headers=auth(owner)).status_code == 200
        tr = client.post(
            f"/api/rooms/{open_code}/tracks", json={"mime": "audio/webm", "elapsed_ms": 0}, headers=auth(owner)
        ).json()
        assert (
            client.put(
                f"/api/room-tracks/{tr['track_id']}/chunks/0",
                content=b"webm-chunk-bytes",
                headers=auth(owner),
            ).status_code
            == 200
        )

        # Tạo thêm 1 phòng đã ENDED để đảm bảo chỉ phòng OPEN mới gọi delete_room
        with SessionLocal() as db:
            open_room = db.query(MeetingRoom).filter(MeetingRoom.code == open_code).one()
            open_room_id = open_room.id
            ended_room = MeetingRoom(
                workspace_id=ws_id,
                code=f"ended-{ws_id}",
                title="Phòng cũ",
                host_id=owner["_user"]["id"],
                status=RoomStatus.ENDED,
                finalized=True,
            )
            db.add(ended_room)
            db.commit()
            ended_room_id = ended_room.id

        open_room_dir = msvc.upload_root() / "rooms" / str(open_room_id)
        ended_room_dir = msvc.upload_root() / "rooms" / str(ended_room_id)
        ended_room_dir.mkdir(parents=True, exist_ok=True)
        (ended_room_dir / "old.webm").write_bytes(b"old")
        assert open_room_dir.exists() and ended_room_dir.exists()

        # Xóa nhóm → phải trả 204 (ngay cả khi LiveKit lỗi), xóa sạch file và đóng phòng đang mở
        r_del = client.delete(f"/api/workspaces/{ws_id}", headers=auth(owner))
        assert r_del.status_code == 204
        assert not audio_file.exists()
        assert not open_room_dir.exists()
        assert not ended_room_dir.exists()
        assert deleted_lk_rooms == [open_code]


def test_remove_member_publishes_workspace_and_affected_board_events(client, monkeypatch):
    from app.api.routes import workspaces as ws_routes

    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(ws_routes, "publish_event", lambda room, msg: events.append((room, msg)))

    owner, ws, board1 = _setup_workspace(client)
    member = register(client, "mem@example.com", "Thành Viên")
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(member))
    board2 = client.post(
        f"/api/workspaces/{ws['id']}/boards", json={"name": "Bảng phụ"}, headers=auth(owner)
    ).json()

    # Giao 1 việc cho member trên board1, không giao việc nào trên board2
    client.post(
        f"/api/boards/{board1['id']}/tasks",
        json={"column_id": board1["columns"][0]["id"], "title": "Việc 1", "assignee_id": member["_user"]["id"]},
        headers=auth(owner),
    )

    events.clear()
    r = client.delete(f"/api/workspaces/{ws['id']}/members/{member['_user']['id']}", headers=auth(owner))
    assert r.status_code == 204

    assert (rt.workspace_room(ws["id"]), {"type": "members_updated"}) in events
    assert (rt.board_room(board1["id"]), {"type": "board_updated", "board_id": board1["id"]}) in events
    assert all(room != rt.board_room(board2["id"]) for room, _ in events)


def test_delete_board_and_column_publish_names_updated(client, monkeypatch):
    from app.api.routes import boards as board_routes

    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(board_routes, "publish_event", lambda room, msg: events.append((room, msg)))

    owner, ws, board1 = _setup_workspace(client)
    col_with_name = board1["columns"][0]["id"]
    col_empty = board1["columns"][1]["id"]

    client.post(
        f"/api/boards/{board1['id']}/tasks",
        json={"column_id": col_with_name, "title": "Việc của Su", "assignee_name": "Su"},
        headers=auth(owner),
    )

    # Xóa cột có thẻ mang assignee_name → phải bắn names_updated
    events.clear()
    assert client.delete(f"/api/columns/{col_with_name}", headers=auth(owner)).status_code == 204
    assert (rt.workspace_room(ws["id"]), {"type": "names_updated"}) in events

    # Xóa cột trống → không cần bắn names_updated
    events.clear()
    assert client.delete(f"/api/columns/{col_empty}", headers=auth(owner)).status_code == 204
    assert events == []

    # Tạo bảng thứ 2 có thẻ mang assignee_name → xóa bảng phải bắn names_updated
    b2 = client.post(f"/api/workspaces/{ws['id']}/boards", json={"name": "Bảng 2"}, headers=auth(owner)).json()
    b2_detail = client.get(f"/api/boards/{b2['id']}", headers=auth(owner)).json()
    client.post(
        f"/api/boards/{b2['id']}/tasks",
        json={"column_id": b2_detail["columns"][0]["id"], "title": "Việc của Duy", "assignee_name": "Duy"},
        headers=auth(owner),
    )
    events.clear()
    assert client.delete(f"/api/boards/{b2['id']}", headers=auth(owner)).status_code == 204
    assert (rt.workspace_room(ws["id"]), {"type": "names_updated"}) in events


def test_realtime_broadcast_times_out_stalled_socket(monkeypatch):
    monkeypatch.setattr(rt, "SEND_TIMEOUT_SEC", 0.05)

    class FastWS:
        def __init__(self):
            self.received = []

        async def send_json(self, msg):
            self.received.append(msg)

    class StalledWS:
        async def send_json(self, msg):
            await asyncio.sleep(5)

    mgr = rt.ConnectionManager()
    fast, stalled = FastWS(), StalledWS()
    mgr.join("board:1", fast)
    mgr.join("board:1", stalled)

    asyncio.run(mgr.broadcast("board:1", {"type": "board_updated"}))
    assert fast.received == [{"type": "board_updated"}]
    assert fast in mgr.rooms["board:1"]
    assert stalled not in mgr.rooms["board:1"]


def test_realtime_redis_listener_closes_pubsub_and_client(monkeypatch):
    closed = {"pubsub": 0, "client": 0}
    attempt = [0]

    class FakePubSub:
        async def subscribe(self, channel):
            pass

        async def listen(self):
            attempt[0] += 1
            if attempt[0] == 1:
                raise RuntimeError("redis connection dropped")
            raise asyncio.CancelledError()
            yield  # pragma: no cover

        async def aclose(self):
            closed["pubsub"] += 1

    class FakeClient:
        def pubsub(self):
            return FakePubSub()

        async def aclose(self):
            closed["client"] += 1

    monkeypatch.setattr(rt.aioredis.Redis, "from_url", classmethod(lambda cls, url: FakeClient()))

    async def fast_sleep(_sec):
        return None

    monkeypatch.setattr(rt.asyncio, "sleep", fast_sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(rt.redis_listener())

    # Cả lần lỗi mạng (attempt 1) lẫn lần hủy task (attempt 2) đều đóng sạch pubsub & client
    assert closed["pubsub"] == 2
    assert closed["client"] == 2


# ---------- Bug #34: reject whitespace-only, clear avatar, IntegrityError, locks ----------


def test_reject_whitespace_only_strings_and_clear_avatar(client):
    owner, ws, board = _setup_workspace(client)
    col_id = board["columns"][0]["id"]
    task = client.post(
        f"/api/boards/{board['id']}/tasks",
        json={"column_id": col_id, "title": "  Việc thật  "},
        headers=auth(owner),
    ).json()
    assert task["title"] == "Việc thật"

    # Toàn dấu cách bị từ chối bằng 422
    assert client.patch("/api/auth/me", json={"full_name": "   "}, headers=auth(owner)).status_code == 422
    assert client.post("/api/workspaces", json={"name": "   "}, headers=auth(owner)).status_code == 422
    assert client.patch(f"/api/workspaces/{ws['id']}", json={"name": " \t\n "}, headers=auth(owner)).status_code == 422
    assert (
        client.post(f"/api/workspaces/{ws['id']}/boards", json={"name": "   "}, headers=auth(owner)).status_code == 422
    )
    assert client.patch(f"/api/boards/{board['id']}", json={"name": "   "}, headers=auth(owner)).status_code == 422
    assert (
        client.post(f"/api/boards/{board['id']}/columns", json={"name": "   "}, headers=auth(owner)).status_code == 422
    )
    assert client.patch(f"/api/columns/{col_id}", json={"name": "   "}, headers=auth(owner)).status_code == 422
    assert (
        client.post(
            f"/api/boards/{board['id']}/tasks",
            json={"column_id": col_id, "title": "   "},
            headers=auth(owner),
        ).status_code
        == 422
    )
    assert (
        client.post(f"/api/tasks/{task['id']}/comments", json={"content": "   "}, headers=auth(owner)).status_code
        == 422
    )

    # PATCH /auth/me: strip avatar_url, giữ nguyên khi không gửi, xóa được khi gửi None hoặc chuỗi trắng
    r1 = client.patch(
        "/api/auth/me", json={"avatar_url": "  https://cdn.example.com/a.png  "}, headers=auth(owner)
    )
    assert r1.status_code == 200 and r1.json()["avatar_url"] == "https://cdn.example.com/a.png"

    r2 = client.patch("/api/auth/me", json={"full_name": "  Nguyễn An  "}, headers=auth(owner))
    assert r2.status_code == 200
    assert r2.json()["full_name"] == "Nguyễn An"
    assert r2.json()["avatar_url"] == "https://cdn.example.com/a.png"

    r3 = client.patch("/api/auth/me", json={"avatar_url": None}, headers=auth(owner))
    assert r3.status_code == 200 and r3.json()["avatar_url"] is None

    client.patch("/api/auth/me", json={"avatar_url": "https://cdn.example.com/b.png"}, headers=auth(owner))
    r4 = client.patch("/api/auth/me", json={"avatar_url": "   "}, headers=auth(owner))
    assert r4.status_code == 200 and r4.json()["avatar_url"] is None


def test_concurrent_register_google_join_accept_no_500(client, monkeypatch):
    # 1. Đăng ký đồng thời cùng email → 1 cái 201, 1 cái 409 (không 500)
    b1 = threading.Barrier(2)

    def do_register():
        with TestClient(app) as c:
            b1.wait()
            return c.post(
                "/api/auth/register",
                json={"email": "race@example.com", "password": "matkhau123", "full_name": "Race User"},
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(f.result() for f in [pool.submit(do_register) for _ in range(2)])
    assert codes == [201, 409]

    # 2. Đăng nhập Google lần đầu đồng thời cùng email → cả hai 200 cùng 1 user_id (không 500)
    monkeypatch.setattr(get_settings(), "GOOGLE_CLIENT_ID", "cid-race.apps.googleusercontent.com")
    monkeypatch.setattr(
        google_auth,
        "verify_google_credential",
        lambda cred, cid=None: google_auth.GoogleUser(
            email="google-race@gmail.com",
            full_name="Google Race",
            avatar_url="https://lh3.googleusercontent.com/a/race",
        ),
    )
    b2 = threading.Barrier(2)

    def do_google():
        with TestClient(app) as c:
            b2.wait()
            r = c.post("/api/auth/google", json={"credential": "valid-google-token-race"})
            return r.status_code, r.json().get("user", {}).get("id")

    with ThreadPoolExecutor(max_workers=2) as pool:
        res = [f.result() for f in [pool.submit(do_google) for _ in range(2)]]
    assert [s for s, _ in res] == [200, 200]
    assert res[0][1] == res[1][1] and res[0][1] is not None

    # 3. Tham gia nhóm bằng mã mời đồng thời → cả hai 200 (idempotent, không 500)
    owner, ws, _ = _setup_workspace(client, "owner-race@example.com")
    joiner = register(client, "joiner@example.com", "Joiner")
    b3 = threading.Barrier(2)

    def do_join():
        with TestClient(app) as c:
            b3.wait()
            return c.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(joiner)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        join_codes = [f.result() for f in [pool.submit(do_join) for _ in range(2)]]
    assert join_codes == [200, 200]

    # 4. Chấp nhận lời mời vào nhóm đồng thời → cả hai 200, chỉ gửi đúng 1 thông báo invite_accepted
    invitee = register(client, "invitee@example.com", "Invitee")
    assert (
        client.post(
            f"/api/workspaces/{ws['id']}/members", json={"email": "invitee@example.com"}, headers=auth(owner)
        ).status_code
        == 201
    )
    inv_id = client.get("/api/notifications", headers=auth(invitee)).json()["items"][0]["id"]
    b4 = threading.Barrier(2)

    def do_accept():
        with TestClient(app) as c:
            b4.wait()
            return c.post(f"/api/notifications/{inv_id}/accept", headers=auth(invitee)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        acc_codes = [f.result() for f in [pool.submit(do_accept) for _ in range(2)]]
    assert acc_codes == [200, 200]
    owner_notes = client.get("/api/notifications", headers=auth(owner)).json()["items"]
    assert sum(1 for n in owner_notes if n["type"] == "invite_accepted") == 1


def test_concurrent_delete_last_two_columns_preserves_one_column(client):
    owner, ws, board = _setup_workspace(client)
    # Bảng mặc định có 4 cột → xóa 2 cột trước để còn đúng 2 cột
    assert client.delete(f"/api/columns/{board['columns'][3]['id']}", headers=auth(owner)).status_code == 204
    assert client.delete(f"/api/columns/{board['columns'][2]['id']}", headers=auth(owner)).status_code == 204

    c1, c2 = board["columns"][0]["id"], board["columns"][1]["id"]
    barrier = threading.Barrier(2)

    def del_col(cid):
        with TestClient(app) as c:
            barrier.wait()
            return c.delete(f"/api/columns/{cid}", headers=auth(owner)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(del_col, c1), pool.submit(del_col, c2)]
        codes = sorted(f.result() for f in futs)
    assert codes == [204, 400]

    remaining = client.get(f"/api/boards/{board['id']}", headers=auth(owner)).json()["columns"]
    assert len(remaining) == 1


def test_concurrent_due_notifications_do_not_duplicate(client):
    owner, ws, board = _setup_workspace(client)
    col_id = board["columns"][0]["id"]
    uid = owner["_user"]["id"]

    client.post(
        f"/api/boards/{board['id']}/tasks",
        json={"column_id": col_id, "title": "Sắp hạn", "assignee_id": uid, "due_date": str(date.today())},
        headers=auth(owner),
    )
    client.post(
        f"/api/boards/{board['id']}/tasks",
        json={
            "column_id": col_id,
            "title": "Quá hạn",
            "assignee_id": uid,
            "due_date": str(date.today() - timedelta(days=2)),
        },
        headers=auth(owner),
    )

    barrier = threading.Barrier(4)

    def fetch_notes():
        with TestClient(app) as c:
            barrier.wait()
            r = c.get("/api/notifications", headers=auth(owner))
            return r.status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = [f.result() for f in [pool.submit(fetch_notes) for _ in range(4)]]
    assert statuses == [200, 200, 200, 200]

    items = client.get("/api/notifications", headers=auth(owner)).json()["items"]
    assert sorted(n["type"] for n in items) == ["task_due_soon", "task_overdue"]


# ---------- Bug #39.4: các kiểm tra biên nhỏ ----------


def test_notifications_limit_validation(client):
    owner = register(client, "notif@example.com")
    assert client.get("/api/notifications?limit=-1", headers=auth(owner)).status_code == 422
    assert client.get("/api/notifications?limit=0", headers=auth(owner)).status_code == 422
    assert client.get("/api/notifications?limit=101", headers=auth(owner)).status_code == 422
    assert client.get("/api/notifications?limit=1", headers=auth(owner)).status_code == 200


def test_websocket_ignores_binary_frames_and_handles_disconnect_before_auth_ok(client):
    from app.api.routes import realtime as rt_routes

    owner, ws, board = _setup_workspace(client)
    token = owner["Authorization"].split()[1]
    col_id = board["columns"][0]["id"]

    # Gửi khung nhị phân sau khi auth_ok → không văng KeyError, vẫn nhận được broadcast bình thường
    with client.websocket_connect(f"/api/ws/boards/{board['id']}") as s:
        s.send_json({"type": "auth", "token": token})
        assert s.receive_json() == {"type": "auth_ok"}
        s.send_bytes(b"\x01\x02\x03")
        client.post(
            f"/api/boards/{board['id']}/tasks",
            json={"column_id": col_id, "title": "Sau binary"},
            headers=auth(owner),
        )
        msg = s.receive_json()
        assert msg["type"] == "board_updated" and msg["board_id"] == board["id"]

    # Ngắt kết nối đúng lúc gửi auth_ok → thoát êm, không sót socket trong manager
    class DisconnectingWS:
        async def accept(self):
            pass

        async def receive_text(self):
            return f'{{"type": "auth", "token": "{token}"}}'

        async def send_json(self, data):
            raise WebSocketDisconnect(code=1001)

    room_name = f"board:{board['id']}"
    asyncio.run(rt_routes._serve(DisconnectingWS(), room_name, lambda: ws["id"]))
    assert room_name not in rt.manager.rooms


def test_accept_invite_resolves_all_pending_and_concurrent_invite_guarded(client):
    owner, ws, _ = _setup_workspace(client)
    lan = register(client, "lan@example.com", "Trần Thị Lan")

    # 1. Gửi 2 lời mời email đồng thời → 1 cái 201, 1 cái 409, chỉ tồn tại 1 pending invite
    barrier = threading.Barrier(2)

    def send_inv():
        with TestClient(app) as c:
            barrier.wait()
            return c.post(
                f"/api/workspaces/{ws['id']}/members",
                json={"email": "lan@example.com"},
                headers=auth(owner),
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(f.result() for f in [pool.submit(send_inv) for _ in range(2)])
    assert codes == [201, 409]

    # 2. Giả lập từng có sẵn 2 thông báo workspace_invite pending trùng → accept phải đóng TẤT CẢ
    with SessionLocal() as db:
        db.add(
            Notification(
                user_id=lan["_user"]["id"],
                type="workspace_invite",
                payload={
                    "workspace_id": ws["id"],
                    "workspace_name": ws["name"],
                    "inviter_id": owner["_user"]["id"],
                    "inviter_name": owner["_user"]["full_name"],
                    "status": "pending",
                },
            )
        )
        db.commit()

    lan_notes = client.get("/api/notifications", headers=auth(lan)).json()["items"]
    assert len(lan_notes) == 2
    assert client.post(f"/api/notifications/{lan_notes[0]['id']}/accept", headers=auth(lan)).status_code == 200

    lan_notes_after = client.get("/api/notifications", headers=auth(lan)).json()["items"]
    assert all(n["is_read"] and n["payload"]["status"] == "accepted" for n in lan_notes_after)
    assert client.get(f"/api/workspaces/{ws['id']}", headers=auth(owner)).json()["pending_invites"] == []


def test_name_claim_does_not_exceed_10_nicknames(client):
    owner, ws, board = _setup_workspace(client)
    member = register(client, "mem@example.com", "Thành Viên")
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(member))
    uid = member["_user"]["id"]

    ten_nicks = [f"Nick{i}" for i in range(10)]
    r_nick = client.patch(
        f"/api/workspaces/{ws['id']}/members/{uid}", json={"nicknames": ten_nicks}, headers=auth(member)
    )
    assert r_nick.status_code == 200 and len(r_nick.json()["nicknames"]) == 10

    client.post(
        f"/api/boards/{board['id']}/tasks",
        json={"column_id": board["columns"][0]["id"], "title": "Việc của Su", "assignee_name": "Su"},
        headers=auth(owner),
    )

    claim = client.post(
        f"/api/workspaces/{ws['id']}/pending-names/claim", json={"key": "su"}, headers=auth(member)
    ).json()
    assert claim["task_count"] == 1
    assert claim["added_nickname"] is None

    members = client.get(f"/api/workspaces/{ws['id']}", headers=auth(owner)).json()["members"]
    mem_row = next(m for m in members if m["user"]["id"] == uid)
    assert mem_row["nicknames"] == ten_nicks


def test_unified_404_messages_prevent_cross_workspace_enumeration(client):
    owner1, ws1, board1 = _setup_workspace(client, "owner1@example.com", "Chủ 1")
    stranger = register(client, "stranger@example.com", "Người ngoài")

    col1_id = board1["columns"][0]["id"]
    task1 = client.post(
        f"/api/boards/{board1['id']}/tasks",
        json={"column_id": col1_id, "title": "Việc bí mật", "assignee_name": "Su"},
        headers=auth(owner1),
    ).json()
    comment1 = client.post(
        f"/api/tasks/{task1['id']}/comments", json={"content": "Bí mật"}, headers=auth(owner1)
    ).json()
    claim1 = client.post(
        f"/api/workspaces/{ws1['id']}/pending-names/claim", json={"key": "su"}, headers=auth(owner1)
    ).json()

    checks = [
        ("GET", f"/api/boards/{board1['id']}", "/api/boards/999999", None),
        ("PATCH", f"/api/columns/{col1_id}", "/api/columns/999999", {"name": "X"}),
        ("GET", f"/api/tasks/{task1['id']}", "/api/tasks/999999", None),
        ("DELETE", f"/api/comments/{comment1['id']}", "/api/comments/999999", None),
        ("POST", f"/api/name-claims/{claim1['id']}/undo", "/api/name-claims/999999/undo", None),
    ]
    for method, existing_url, missing_url, body in checks:
        r_existing = client.request(method, existing_url, json=body, headers=auth(stranger))
        r_missing = client.request(method, missing_url, json=body, headers=auth(stranger))
        assert r_existing.status_code == 404, (method, existing_url, r_existing.status_code)
        assert r_missing.status_code == 404, (method, missing_url, r_missing.status_code)
        assert r_existing.json()["detail"] == r_missing.json()["detail"], (
            method,
            existing_url,
            r_existing.json()["detail"],
            r_missing.json()["detail"],
        )
