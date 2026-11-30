"""Test cho các bản sửa lỗi mức CAO phần backend core (#18, #19, #20, #21, #22)."""

import asyncio
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
import uvicorn.logging
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from app.core import log_redact, realtime as rt
from app.core.database import SessionLocal
from app.main import app
from app.models import ExtractedTask, ExtractedTaskStatus, Meeting, MeetingStatus, NameClaim, Task, WorkspaceMember
from tests.conftest import auth, register


def _setup_ws(client: TestClient, email: str = "owner@example.com", name: str = "Trưởng Nhóm"):
    owner = register(client, email, name)
    ws = client.post("/api/workspaces", json={"name": "Nhóm KLTN"}, headers=auth(owner)).json()
    board = client.get(f"/api/boards/{ws['boards'][0]['id']}", headers=auth(owner)).json()
    return owner, ws, board


# ---------- Bug #18: thành viên thường không thể xóa bảng / xóa cột để vượt rào 403 ----------


def test_regular_member_cannot_delete_board_or_column(client):
    owner, ws, board = _setup_ws(client)
    member = register(client, "mem@example.com", "Thành Viên")
    stranger = register(client, "out@example.com", "Người ngoài")
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(member))

    col_with_task = board["columns"][0]["id"]
    col_empty = board["columns"][1]["id"]
    t = client.post(
        f"/api/boards/{board['id']}/tasks",
        json={"column_id": col_with_task, "title": "Việc của trưởng nhóm", "assignee_id": owner["_user"]["id"]},
        headers=auth(owner),
    ).json()

    # Thành viên thường không được xóa thẻ, cũng KHÔNG được vượt rào bằng xóa cột hoặc xóa bảng
    assert client.delete(f"/api/tasks/{t['id']}", headers=auth(member)).status_code == 403
    assert client.delete(f"/api/columns/{col_with_task}", headers=auth(member)).status_code == 403
    assert client.delete(f"/api/columns/{col_empty}", headers=auth(member)).status_code == 403
    assert client.delete(f"/api/boards/{board['id']}", headers=auth(member)).status_code == 403

    # Người ngoài nhóm vẫn nhận 404 thống nhất (không lộ tồn tại bằng 403)
    assert client.delete(f"/api/boards/{board['id']}", headers=auth(stranger)).status_code == 404
    assert client.delete(f"/api/columns/{col_with_task}", headers=auth(stranger)).status_code == 404

    # Thẻ và bảng vẫn nguyên vẹn
    assert client.get(f"/api/tasks/{t['id']}", headers=auth(owner)).status_code == 200

    # Trưởng nhóm vẫn xóa cột và xóa bảng bình thường
    assert client.delete(f"/api/columns/{col_empty}", headers=auth(owner)).status_code == 204
    assert client.delete(f"/api/boards/{board['id']}", headers=auth(owner)).status_code == 204


# ---------- Bug #19: ngắt WebSocket (mã 1008) ngay khi thành viên bị xóa khỏi nhóm ----------


def test_connection_manager_evict_user_and_redis_listener_control_event(monkeypatch):
    class FakeWS:
        def __init__(self):
            self.received: list[dict] = []
            self.closed_code: int | None = None

        async def send_json(self, msg):
            self.received.append(msg)

        async def close(self, code: int = 1000):
            self.closed_code = code

    mgr = rt.ConnectionManager()
    u1_a, u1_b, u2 = FakeWS(), FakeWS(), FakeWS()
    mgr.connect("workspace:7", u1_a, user_id=1)
    mgr.connect("workspace:7", u1_b, user_id=1)
    mgr.connect("workspace:7", u2, user_id=2)

    # 1. evict_user đóng mọi socket của user 1 với mã 1008, giữ nguyên user 2
    asyncio.run(mgr.evict_user("workspace:7", 1))
    assert u1_a.closed_code == 1008 and u1_b.closed_code == 1008
    assert u2.closed_code is None
    assert u1_a not in mgr.rooms["workspace:7"] and u1_b not in mgr.rooms["workspace:7"]
    assert u2 in mgr.rooms["workspace:7"]

    # 2. redis_listener xử lý nội bộ "_evict_user" (không broadcast ra client) trước khi phát "room_updated"
    u1_live, u2_live = FakeWS(), FakeWS()
    listener_mgr = rt.ConnectionManager()
    listener_mgr.connect("workspace:9", u1_live, user_id=10)
    listener_mgr.connect("workspace:9", u2_live, user_id=20)
    monkeypatch.setattr(rt, "manager", listener_mgr)

    class FakePubSub:
        async def subscribe(self, channel):
            pass

        async def listen(self):
            yield {
                "type": "message",
                "data": json.dumps(
                    {"room": "workspace:9", "message": {"type": rt.EVICT_USER_EVENT, "user_id": 10}}
                ),
            }
            yield {
                "type": "message",
                "data": json.dumps(
                    {"room": "workspace:9", "message": {"type": "room_updated", "room_code": "secret-room-code"}}
                ),
            }
            raise asyncio.CancelledError()

        async def aclose(self):
            pass

    class FakeClient:
        def pubsub(self):
            return FakePubSub()

        async def aclose(self):
            pass

    monkeypatch.setattr(rt.aioredis.Redis, "from_url", classmethod(lambda cls, url: FakeClient()))

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(rt.redis_listener())

    # User bị kích bị đóng mã 1008 và KHÔNG nhận được cả _evict_user lẫn room_code
    assert u1_live.closed_code == 1008
    assert u1_live.received == []
    # User còn lại KHÔNG thấy sự kiện nội bộ _evict_user, chỉ nhận đúng room_updated
    assert u2_live.closed_code is None
    assert u2_live.received == [{"type": "room_updated", "room_code": "secret-room-code"}]


def test_remove_member_evicts_kicked_user_websockets_and_publishes_eviction(client, monkeypatch):
    owner, ws, board1 = _setup_ws(client)
    lan = register(client, "lan@example.com", "Trần Thị Lan")
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(lan))
    board2 = client.post(
        f"/api/workspaces/{ws['id']}/boards", json={"name": "Bảng 2"}, headers=auth(owner)
    ).json()

    published: list[tuple[str, dict]] = []
    monkeypatch.setattr(rt, "publish_event", lambda room, msg: published.append((room, msg)))

    tok_owner = owner["Authorization"].split()[1]
    tok_lan = lan["Authorization"].split()[1]
    lan_id = lan["_user"]["id"]

    with (
        client.websocket_connect(f"/api/ws/workspaces/{ws['id']}") as ws_owner,
        client.websocket_connect(f"/api/ws/workspaces/{ws['id']}") as ws_lan,
        client.websocket_connect(f"/api/ws/boards/{board2['id']}") as board_lan,
    ):
        for sock, tok in ((ws_owner, tok_owner), (ws_lan, tok_lan), (board_lan, tok_lan)):
            sock.send_json({"type": "auth", "token": tok})
            assert sock.receive_json() == {"type": "auth_ok"}

        # Trưởng nhóm xóa Lan khỏi nhóm
        r = client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(owner))
        assert r.status_code == 204

        # Phải phát sự kiện nội bộ _evict_user cho phòng workspace VÀ mọi bảng của nhóm (kể cả board2)
        evict_msg = {"type": rt.EVICT_USER_EVENT, "user_id": lan_id}
        assert (rt.workspace_room(ws["id"]), evict_msg) in published
        assert (rt.board_room(board1["id"]), evict_msg) in published
        assert (rt.board_room(board2["id"]), evict_msg) in published

        # Cả 2 WebSocket của Lan bị đóng ngay với mã 1008
        with pytest.raises(WebSocketDisconnect) as exc_ws:
            ws_lan.receive_json()
        assert exc_ws.value.code == 1008

        with pytest.raises(WebSocketDisconnect) as exc_board:
            board_lan.receive_json()
        assert exc_board.value.code == 1008

        # WebSocket của trưởng nhóm vẫn sống bình thường
        asyncio.run(rt.manager.broadcast(rt.workspace_room(ws["id"]), {"type": "members_updated"}))
        assert ws_owner.receive_json() == {"type": "members_updated"}


# ---------- Bug #20: remove_member xóa assignee_id ở ExtractedTask + người rời nhóm không nhận nhắc hạn ----------


def test_remove_member_clears_extracted_tasks_and_blocks_due_notifications(client):
    owner, ws1, board1 = _setup_ws(client, "owner1@example.com")
    lan = register(client, "lan@example.com", "Trần Thị Lan")
    client.post("/api/workspaces/join", json={"invite_code": ws1["invite_code"]}, headers=auth(lan))

    # Nhóm 2 mà Lan vẫn ở lại
    ws2 = client.post("/api/workspaces", json={"name": "Nhóm 2"}, headers=auth(owner)).json()
    board2 = client.get(f"/api/boards/{ws2['boards'][0]['id']}", headers=auth(owner)).json()
    client.post("/api/workspaces/join", json={"invite_code": ws2["invite_code"]}, headers=auth(lan))

    lan_id = lan["_user"]["id"]
    with SessionLocal() as db:
        m1 = Meeting(
            workspace_id=ws1["id"],
            title="Họp nhóm 1",
            meeting_date=date(2026, 11, 16),
            source_type="text",
            status=MeetingStatus.REVIEW,
            progress=100,
            created_by=owner["_user"]["id"],
        )
        m2 = Meeting(
            workspace_id=ws2["id"],
            title="Họp nhóm 2",
            meeting_date=date(2026, 11, 16),
            source_type="text",
            status=MeetingStatus.REVIEW,
            progress=100,
            created_by=owner["_user"]["id"],
        )
        db.add_all([m1, m2])
        db.flush()
        d1_pending = ExtractedTask(
            meeting_id=m1.id, title="Nháp 1", assignee_id=lan_id, status=ExtractedTaskStatus.PENDING
        )
        d1_accepted = ExtractedTask(
            meeting_id=m1.id, title="Nháp đã đẩy", assignee_id=lan_id, status=ExtractedTaskStatus.ACCEPTED
        )
        d2_other_ws = ExtractedTask(
            meeting_id=m2.id, title="Nháp nhóm 2", assignee_id=lan_id, status=ExtractedTaskStatus.PENDING
        )
        db.add_all([d1_pending, d1_accepted, d2_other_ws])
        db.commit()
        d1_ids = (d1_pending.id, d1_accepted.id)
        d2_id = d2_other_ws.id

    # Giao việc sắp hạn ở nhóm 1 và nhóm 2 cho Lan
    t1 = client.post(
        f"/api/boards/{board1['id']}/tasks",
        json={
            "column_id": board1["columns"][0]["id"],
            "title": "Việc nhóm 1",
            "assignee_id": lan_id,
            "due_date": str(date.today()),
        },
        headers=auth(owner),
    ).json()
    t2 = client.post(
        f"/api/boards/{board2['id']}/tasks",
        json={
            "column_id": board2["columns"][0]["id"],
            "title": "Việc nhóm 2",
            "assignee_id": lan_id,
            "due_date": str(date.today()),
        },
        headers=auth(owner),
    ).json()

    # Xóa Lan khỏi nhóm 1 → toàn bộ ExtractedTask ở nhóm 1 bị gỡ assignee_id, nhóm 2 giữ nguyên
    assert client.delete(f"/api/workspaces/{ws1['id']}/members/{lan_id}", headers=auth(owner)).status_code == 204

    with SessionLocal() as db:
        for did in d1_ids:
            assert db.get(ExtractedTask, did).assignee_id is None
        assert db.get(ExtractedTask, d2_id).assignee_id == lan_id

        # Phòng thủ chiều sâu: giả sử 1 task ở nhóm 1 vẫn còn dính assignee_id = lan_id trong CSDL
        stale_task = db.get(Task, t1["id"])
        stale_task.assignee_id = lan_id
        stale_task.due_date = date.today() - timedelta(days=1)
        db.commit()

    # Lan xem thông báo → chỉ được nhắc việc của nhóm 2 (còn là thành viên), KHÔNG nhận nhắc hạn từ nhóm 1
    notes = client.get("/api/notifications", headers=auth(lan)).json()["items"]
    due_notes = [n for n in notes if n["type"] in {"task_due_soon", "task_overdue"}]
    assert len(due_notes) == 1
    assert due_notes[0]["payload"]["task_id"] == t2["id"]
    assert due_notes[0]["payload"]["workspace_id"] == ws2["id"]


# ---------- Bug #21: RedactSecretsFilter giữ nguyên cấu trúc args cho uvicorn AccessFormatter ----------


def test_redact_secrets_filter_compatible_with_uvicorn_access_formatter():
    flt = log_redact.RedactSecretsFilter()
    fmt = uvicorn.logging.AccessFormatter(fmt='%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False)

    # 1. Chuẩn 5-tuple của uvicorn.access có ?ticket=... và ?token=...
    for path, secret, expected_key in (
        ("/api/meetings/3/audio?ticket=eyJsecret.jwt&foo=1", "eyJsecret.jwt", "ticket=***"),
        ("/api/ws/boards/1?token=bi-mat-123", "bi-mat-123", "token=***"),
    ):
        record = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            __file__,
            1,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:5000", "GET", path, "1.1", 200),
            None,
        )
        assert flt.filter(record) is True
        assert isinstance(record.args, tuple) and len(record.args) == 5
        assert isinstance(record.args[4], int) and record.args[4] == 200
        formatted = fmt.format(record)
        assert secret not in formatted
        assert expected_key in formatted

    # 2. Dict args được giữ nguyên dạng dict và che bí mật
    dict_rec = logging.LogRecord(
        "uvicorn.error", logging.INFO, __file__, 1, "open %(url)s %(code)d", {"url": "/ws?token=abc", "code": 101}, None
    )
    assert flt.filter(dict_rec) is True
    assert isinstance(dict_rec.args, dict)
    assert dict_rec.getMessage() == "open /ws?token=*** 101"

    # 3. Chuỗi mẫu không có args
    plain_rec = logging.LogRecord(
        "uvicorn.error", logging.WARNING, __file__, 1, "bad link /audio?ticket=xyz&a=1", (), None
    )
    assert flt.filter(plain_rec) is True
    assert plain_rec.getMessage() == "bad link /audio?ticket=***&a=1"

    # 4. Placeholder định dạng nằm ngay sau ticket=%s không gây TypeError và vẫn che bí mật
    split_rec = logging.LogRecord(
        "uvicorn.error", logging.INFO, __file__, 1, "GET /audio?ticket=%s", ("super-secret",), None
    )
    assert flt.filter(split_rec) is True
    assert split_rec.getMessage() == "GET /audio?ticket=***"


# ---------- Bug #22: chặn tự nhận nhiều tên (409) và khóa chống tranh chấp khi claim ----------


def test_name_claim_rejects_second_active_claim_and_handles_concurrency(client):
    owner, ws, board = _setup_ws(client)
    minh = register(client, "minh@example.com", "Lê Quang Minh")
    lan = register(client, "lan@example.com", "Trần Thị Lan")
    duy = register(client, "duy@example.com", "Phạm Đức Duy")
    for u in (minh, lan, duy):
        client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(u))

    col_id = board["columns"][0]["id"]
    for name in ("Su", "Tí", "Tèo"):
        client.post(
            f"/api/boards/{board['id']}/tasks",
            json={"column_id": col_id, "title": f"Việc của {name}", "assignee_name": name},
            headers=auth(owner),
        )

    # 1. Cùng 1 người bấm đúp / gửi đồng thời 2 yêu cầu nhận tên khác nhau → 1 cái 200, 1 cái 409
    b_same = threading.Barrier(2, timeout=5)

    def claim_as(user_headers, key):
        with TestClient(app) as c:
            b_same.wait()
            return c.post(
                f"/api/workspaces/{ws['id']}/pending-names/claim", json={"key": key}, headers=auth(user_headers)
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(claim_as, minh, "su"), pool.submit(claim_as, minh, "tí")]
        resps = [f.result() for f in futs]
    assert sorted(r.status_code for r in resps) == [200, 409]
    won = next(r.json() for r in resps if r.status_code == 200)

    # Gọi thêm lần nữa tuần tự cũng bị 409
    other_key = "tí" if won["name"].lower() == "su" else "su"
    assert (
        client.post(
            f"/api/workspaces/{ws['id']}/pending-names/claim", json={"key": other_key}, headers=auth(minh)
        ).status_code
        == 409
    )

    with SessionLocal() as db:
        active_minh = db.scalars(
            select(NameClaim).where(
                NameClaim.workspace_id == ws["id"],
                NameClaim.user_id == minh["_user"]["id"],
                NameClaim.undone_at.is_(None),
            )
        ).all()
        assert len(active_minh) == 1

    # Hoàn tác cho Minh → Minh lại được phép nhận tên
    assert client.post(f"/api/name-claims/{won['id']}/undo", headers=auth(owner)).status_code == 200
    assert (
        client.post(
            f"/api/workspaces/{ws['id']}/pending-names/claim", json={"key": other_key}, headers=auth(minh)
        ).status_code
        == 200
    )

    # 2. Hai người khác nhau (Lan & Duy) cùng bấm nhận tên "Tèo" đồng thời → 1 cái 200, 1 cái 404
    b_two = threading.Barrier(2, timeout=5)

    def claim_teo(user_headers):
        with TestClient(app) as c:
            b_two.wait()
            return c.post(
                f"/api/workspaces/{ws['id']}/pending-names/claim", json={"key": "tèo"}, headers=auth(user_headers)
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(claim_teo, lan), pool.submit(claim_teo, duy)]
        codes = sorted(f.result() for f in futs)
    assert codes == [200, 404]

    # Chỉ đúng 1 người có biệt danh "Tèo" và chỉ có đúng 1 bản ghi NameClaim cho "tèo"
    with SessionLocal() as db:
        claims_teo = db.scalars(
            select(NameClaim).where(NameClaim.workspace_id == ws["id"], NameClaim.name_key == "tèo")
        ).all()
        assert len(claims_teo) == 1
        m_lan = db.get(WorkspaceMember, (ws["id"], lan["_user"]["id"]))
        m_duy = db.get(WorkspaceMember, (ws["id"], duy["_user"]["id"]))
        holders = [m for m in (m_lan, m_duy) if "Tèo" in (m.nicknames or [])]
        assert len(holders) == 1
