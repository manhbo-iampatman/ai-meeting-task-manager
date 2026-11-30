"""Test bảo mật S4(a/b/c) — thu hồi đầy đủ quyền phòng họp trực tuyến khi thành viên bị xóa khỏi nhóm:
- S4(a): Đuổi khỏi LiveKit (RemoveParticipant), chuyển quyền host_id ngay lập tức khi xóa thành viên,
  và reconcile / leave_room không bao giờ giữ hoặc thăng chức người ngoài nhóm thành chủ phòng.
- S4(b): Chặn người bị xóa dùng lại link phòng đang mở (POST /api/rooms/{code}/join) để tự chui lại
  vào nhóm; nhưng nếu trưởng nhóm mời lại hợp lệ thì vẫn vào lại bình thường.
- S4(c): Chặn thành viên đã bị xóa gửi tiếp chunk (PUT /room-tracks/{id}/chunks/{seq}) hoặc chốt track
  (POST /room-tracks/{id}/finish) để bơm âm thanh đến muộn; và chặn append_chunk sau khi track đã finished (409).
"""

from datetime import timedelta
import json

import httpx
import jwt
import pytest
from fastapi import HTTPException
from sqlalchemy import delete

from app.core import livekit as lk
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models import MeetingRoom, MeetingStatus, MeetingTrack, RoomStatus, User, WorkspaceMember
from app.services import meeting_service, room_service
from tests.conftest import auth, register
from tests.test_rooms import FakeLiveKit, _open, _setup


@pytest.fixture
def fake_livekit(monkeypatch):
    fake = FakeLiveKit()
    monkeypatch.setattr(lk, "get_livekit", lambda: fake)
    return fake


@pytest.fixture
def fake_queue(monkeypatch):
    queued = {"meetings": [], "late": []}

    def fake_enqueue(meeting):
        queued["meetings"].append(meeting.id)
        meeting.status, meeting.progress, meeting.error, meeting.status_note = MeetingStatus.QUEUED, 0, None, None

    monkeypatch.setattr(meeting_service, "enqueue_transcription", fake_enqueue)
    monkeypatch.setattr(
        meeting_service,
        "enqueue_late_track",
        lambda track_id, force=False: queued["late"].append((track_id, force)),
    )
    return queued


# ---------- S4(a): LiveKitAPI.remove_participant & helper ----------


def test_livekit_remove_participant_calls_twirp_with_ref_counted_client(monkeypatch):
    captured: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        return httpx.Response(200, json={})

    api = lk.LiveKitAPI()
    monkeypatch.setattr(api, "_build_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        api.remove_participant("room-xyz", "42")
        assert len(captured) == 1
        req = captured[0]
        assert str(req.url).endswith("/twirp/livekit.RoomService/RemoveParticipant")
        assert json.loads(req.content) == {"room": "room-xyz", "identity": "42"}
        token = req.headers["Authorization"].removeprefix("Bearer ")
        claims = jwt.decode(token, get_settings().LIVEKIT_API_SECRET, algorithms=["HS256"])
        assert claims["video"]["roomAdmin"] is True
        assert claims["video"]["room"] == "room-xyz"
        # Ref-count client đã được giải phóng sạch sau khi gọi xong
        assert api._in_flight == {}
    finally:
        api.close()


def test_livekit_remove_participant_ignores_404_disabled_and_errors(monkeypatch):
    # 1. HTTP 404 (phòng hoặc người tham gia không còn) → bỏ qua êm
    api_404 = lk.LiveKitAPI()
    monkeypatch.setattr(
        api_404,
        "_build_client",
        lambda: httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(404, json={"code": "not_found"}))),
    )
    try:
        api_404.remove_participant("room-gone", "99")
    finally:
        api_404.close()

    # 2. HTTP 500 → log cảnh báo và không ném lỗi
    api_500 = lk.LiveKitAPI()
    monkeypatch.setattr(
        api_500,
        "_build_client",
        lambda: httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(500, text="internal error"))),
    )
    try:
        api_500.remove_participant("room-err", "99")
    finally:
        api_500.close()

    # 3. Lỗi mạng (ConnectError) → không ném lỗi
    def raise_connect(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    api_net = lk.LiveKitAPI()
    monkeypatch.setattr(api_net, "_build_client", lambda: httpx.Client(transport=httpx.MockTransport(raise_connect)))
    try:
        api_net.remove_participant("room-net", "99")
    finally:
        api_net.close()

    # 4. LiveKit bị tắt (LIVEKIT_URL rỗng) → không gọi HTTP
    called = {"n": 0}

    def should_not_run(req: httpx.Request) -> httpx.Response:
        called["n"] += 1
        return httpx.Response(200, json={})

    monkeypatch.setattr(get_settings(), "LIVEKIT_URL", "")
    api_off = lk.LiveKitAPI()
    monkeypatch.setattr(api_off, "_build_client", lambda: httpx.Client(transport=httpx.MockTransport(should_not_run)))
    try:
        api_off.remove_participant("room-off", "99")
        assert called["n"] == 0
    finally:
        api_off.close()

    # 5. Helper module-level lk.remove_participant bắt LiveKitError êm khi FakeLiveKit down
    fake = FakeLiveKit()
    fake.down = True
    monkeypatch.setattr(lk, "get_livekit", lambda: fake)
    lk.remove_participant("room-down", "99")


# ---------- S4(a): remove_member, reconcile, leave_room ----------


def test_remove_member_kicks_from_livekit_and_reassigns_host_id(client, fake_livekit):
    nam, lan, ws = _setup(client)
    minh = register(client, "minh@example.com", "Lê Văn Minh")
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(minh))
    nam_id, lan_id, minh_id = nam["_user"]["id"], lan["_user"]["id"], minh["_user"]["id"]

    # Lan mở phòng → Lan là chủ phòng (host_id)
    room = _open(client, lan, ws)
    code = room["code"]
    assert room["is_host"] is True
    fake_livekit.inside[code] = [lan_id, minh_id, nam_id]

    with SessionLocal() as db:
        r = room_service.get_room_by_code(db, code)
        r.host_absent_since = room_service.now_utc() - timedelta(seconds=20)
        db.commit()

    # Trưởng nhóm (Nam) xóa Lan khỏi nhóm
    res = client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(nam))
    assert res.status_code == 204

    # 1. Đuổi Lan khỏi LiveKit ngay lập tức
    assert (code, str(lan_id)) in fake_livekit.removed
    assert lan_id not in fake_livekit.inside[code]

    # 2. DB cập nhật host_id về trưởng nhóm, xóa host_absent_since và ghi lan_id vào kicked_user_ids
    with SessionLocal() as db:
        r = room_service.get_room_by_code(db, code)
        assert r.host_id == nam_id
        assert r.host_absent_since is None
        assert lan_id in (r.kicked_user_ids or [])

    # 3. Đẩy metadata chủ phòng mới sang LiveKit
    assert fake_livekit.rooms[code]["host_id"] == nam_id

    # 4. Lan không còn quyền chủ phòng / điều khiển phòng
    info_lan = client.get(f"/api/rooms/{code}", headers=auth(lan)).json()
    assert info_lan["is_member"] is False
    assert info_lan["is_host"] is False
    assert info_lan["can_control"] is False
    assert client.post(f"/api/rooms/{code}/recording/start", headers=auth(lan)).status_code == 404
    assert client.post(f"/api/rooms/{code}/end", headers=auth(lan)).status_code == 404


def test_remove_member_succeeds_even_when_livekit_is_down(client, fake_livekit):
    nam, lan, ws = _setup(client)
    nam_id, lan_id = nam["_user"]["id"], lan["_user"]["id"]
    code = _open(client, lan, ws)["code"]

    # LiveKit sập → remove_member vẫn phải hoàn tất 204, đổi host_id và ghi kicked_user_ids
    fake_livekit.down = True
    res = client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(nam))
    assert res.status_code == 204

    with SessionLocal() as db:
        r = room_service.get_room_by_code(db, code)
        assert r.host_id == nam_id
        assert lan_id in (r.kicked_user_ids or [])


def test_voluntary_leave_workspace_kicks_livekit_and_reassigns_host_without_kicked_ban(client, fake_livekit):
    nam, lan, ws = _setup(client)
    nam_id, lan_id = nam["_user"]["id"], lan["_user"]["id"]
    code = _open(client, lan, ws)["code"]
    fake_livekit.inside[code] = [lan_id, nam_id]

    # Lan tự rời nhóm (user_id == user.id)
    res = client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(lan))
    assert res.status_code == 204
    assert (code, str(lan_id)) in fake_livekit.removed
    assert fake_livekit.rooms[code]["host_id"] == nam_id

    with SessionLocal() as db:
        r = room_service.get_room_by_code(db, code)
        assert r.host_id == nam_id
        assert lan_id not in (r.kicked_user_ids or [])


def test_reconcile_never_keeps_or_promotes_non_member_host(client, fake_livekit):
    nam, lan, ws = _setup(client)
    minh = register(client, "minh@example.com", "Lê Văn Minh")
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(minh))
    nam_id, lan_id, minh_id = nam["_user"]["id"], lan["_user"]["id"], minh["_user"]["id"]

    # Kịch bản 1: host_id hiện tại không còn là thành viên (mô phỏng DB lệch), Minh đang trong phòng
    code = _open(client, lan, ws)["code"]
    fake_livekit.inside[code] = [lan_id, minh_id]
    with SessionLocal() as db:
        db.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == ws["id"],
                WorkspaceMember.user_id == lan_id,
            )
        )
        db.commit()
        room_service.reconcile(db)
        r = room_service.get_room_by_code(db, code)
        assert r.host_id == minh_id
        assert r.host_absent_since is None
    assert fake_livekit.rooms[code]["host_id"] == minh_id
    assert (code, str(lan_id)) in fake_livekit.removed
    assert lan_id not in fake_livekit.inside[code]

    # Kịch bản 2: host_id (Minh) là thành viên hợp lệ nhưng vắng quá 1 phút;
    # trong LiveKit có [lan_id (ngoài nhóm, vào sớm hơn!), nam_id (thành viên hợp lệ)].
    # reconcile PHẢI bỏ qua lan_id, thăng chức nam_id và đuổi lan_id khỏi LiveKit!
    fake_livekit.removed.clear()
    fake_livekit.inside[code] = [lan_id, nam_id]
    wait = get_settings().ROOM_HOST_ABSENT_SEC
    with SessionLocal() as db:
        r = room_service.get_room_by_code(db, code)
        r.host_absent_since = room_service.now_utc() - timedelta(seconds=wait + 5)
        db.commit()
        room_service.reconcile(db)
        r = room_service.get_room_by_code(db, code)
        assert r.host_id == nam_id
        assert r.host_absent_since is None
    assert fake_livekit.rooms[code]["host_id"] == nam_id
    assert (code, str(lan_id)) in fake_livekit.removed

    # Kịch bản 3: chỉ còn người ngoài nhóm (lan_id) nán lại trong LiveKit → KHÔNG được giữ phòng mở
    # và KHÔNG được thăng chức lan_id; đặt empty_since và đuổi lan_id
    fake_livekit.removed.clear()
    fake_livekit.inside[code] = [lan_id]
    with SessionLocal() as db:
        r = room_service.get_room_by_code(db, code)
        r.first_joined_at = room_service.now_utc() - timedelta(minutes=2)
        r.empty_since = None
        r.host_absent_since = room_service.now_utc() - timedelta(seconds=wait + 5)
        db.commit()
        room_service.reconcile(db)
        r = room_service.get_room_by_code(db, code)
        assert r.host_id == nam_id
        assert r.empty_since is not None
    assert (code, str(lan_id)) in fake_livekit.removed


def test_reconcile_reassigns_non_member_host_to_owner_when_room_empty(client, fake_livekit):
    nam, lan, ws = _setup(client)
    nam_id, lan_id = nam["_user"]["id"], lan["_user"]["id"]
    code = _open(client, lan, ws)["code"]
    fake_livekit.inside[code] = [lan_id]

    with SessionLocal() as db:
        r = room_service.get_room_by_code(db, code)
        r.first_joined_at = room_service.now_utc() - timedelta(minutes=2)
        db.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == ws["id"],
                WorkspaceMember.user_id == lan_id,
            )
        )
        db.commit()
        room_service.reconcile(db)
        r = room_service.get_room_by_code(db, code)
        assert r.host_id == nam_id
        assert r.empty_since is not None
    assert fake_livekit.rooms[code]["host_id"] == nam_id
    assert (code, str(lan_id)) in fake_livekit.removed


def test_leave_room_never_promotes_non_member_and_ends_when_only_non_member_left(client, fake_livekit):
    nam, lan, ws = _setup(client)
    minh = register(client, "minh@example.com", "Lê Văn Minh")
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(minh))
    nam_id, lan_id, minh_id = nam["_user"]["id"], lan["_user"]["id"], minh["_user"]["id"]

    code = _open(client, nam, ws)["code"]
    # Xóa Lan khỏi nhóm nhưng giả lập Lan vẫn nán lại LiveKit ở vị trí đầu danh sách (vào sớm hơn Minh)
    assert client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(nam)).status_code == 204
    fake_livekit.removed.clear()
    fake_livekit.inside[code] = [nam_id, lan_id, minh_id]

    # Nam (chủ phòng) bấm Rời phòng → PHẢI bỏ qua Lan, nhượng quyền cho Minh và đuổi Lan khỏi LiveKit
    r = client.post(f"/api/rooms/{code}/leave", headers=auth(nam))
    assert r.status_code == 200
    assert r.json()["room"]["status"] == RoomStatus.OPEN
    assert r.json()["room"]["host"]["id"] == minh_id
    assert fake_livekit.rooms[code]["host_id"] == minh_id
    assert (code, str(lan_id)) in fake_livekit.removed

    # Minh (chủ phòng mới) rời phòng khi chỉ còn Lan (ngoài nhóm) bám lại trong LiveKit → phòng PHẢI kết thúc luôn
    fake_livekit.inside[code] = [minh_id, lan_id]
    r2 = client.post(f"/api/rooms/{code}/leave", headers=auth(minh))
    assert r2.status_code == 200
    assert r2.json()["room"]["status"] == RoomStatus.ENDED
    assert code not in fake_livekit.rooms


# ---------- S4(b): Chặn người bị xóa chui lại vào nhóm qua POST /rooms/{code}/join ----------


def test_kicked_user_cannot_reenter_workspace_via_open_room_join(client, fake_livekit):
    nam, lan, ws = _setup(client)
    lan_id = lan["_user"]["id"]
    code = _open(client, nam, ws)["code"]

    # Trưởng nhóm xóa Lan trong khi phòng đang mở
    assert client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(nam)).status_code == 204

    # Lan dùng lại link phòng đang mở để gọi POST /rooms/{code}/join → 403, KHÔNG tự thêm lại vào WorkspaceMember
    r = client.post(f"/api/rooms/{code}/join", headers=auth(lan))
    assert r.status_code == 403
    assert "bị xóa khỏi nhóm" in r.json()["detail"]

    with SessionLocal() as db:
        assert db.get(WorkspaceMember, (ws["id"], lan_id)) is None
    assert client.get(f"/api/workspaces/{ws['id']}", headers=auth(lan)).status_code == 404

    # Người ngoài hợp lệ (chưa từng bị xóa) vẫn dùng link phòng để vào nhóm bình thường
    minh = register(client, "minh@example.com", "Lê Văn Minh")
    r_ok = client.post(f"/api/rooms/{code}/join", headers=auth(minh))
    assert r_ok.status_code == 200
    assert r_ok.json()["joined_workspace"] is True
    assert r_ok.json()["room"]["is_member"] is True


def test_reinvited_user_can_join_open_room_again(client, fake_livekit):
    nam, lan, ws = _setup(client)
    lan_id = lan["_user"]["id"]
    code = _open(client, nam, ws)["code"]

    # 1. Xóa Lan → bị chặn 403 khi join phòng
    assert client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(nam)).status_code == 204
    assert client.post(f"/api/rooms/{code}/join", headers=auth(lan)).status_code == 403

    # 2. Trưởng nhóm mời lại Lan hợp lệ qua email và Lan chấp nhận → thành viên trở lại
    r_inv = client.post(
        f"/api/workspaces/{ws['id']}/members",
        json={"email": "lan@example.com"},
        headers=auth(nam),
    )
    assert r_inv.status_code == 201
    inv_id = client.get("/api/notifications", headers=auth(lan)).json()["items"][0]["id"]
    assert client.post(f"/api/notifications/{inv_id}/accept", headers=auth(lan)).status_code == 200

    # 3. Lan giờ là thành viên hợp lệ → join lại phòng đang mở thành công
    r_join = client.post(f"/api/rooms/{code}/join", headers=auth(lan))
    assert r_join.status_code == 200
    assert r_join.json()["joined_workspace"] is False
    assert r_join.json()["room"]["is_member"] is True
    assert r_join.json()["token"]

    # 4. Nếu bị xóa lần nữa trong cùng phòng → lại bị chặn 403
    assert client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(nam)).status_code == 204
    assert client.post(f"/api/rooms/{code}/join", headers=auth(lan)).status_code == 403


# ---------- S4(c): Chặn append_chunk & finish_track sau khi bị xóa; chặn append sau finish (409) ----------


def test_kicked_user_blocked_from_append_chunk_finish_track_and_create_track(client, fake_livekit, fake_queue):
    nam, lan, ws = _setup(client)
    lan_id = lan["_user"]["id"]
    code = _open(client, nam, ws)["code"]
    assert client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam)).status_code == 200

    # Lan mở track và gửi khúc 0 khi vẫn còn là thành viên
    lan_tid = client.post(f"/api/rooms/{code}/tracks", json={"mime": "audio/webm"}, headers=auth(lan)).json()["track_id"]
    r0 = client.put(f"/api/room-tracks/{lan_tid}/chunks/0", content=b"0|2|Chao moi nguoi.", headers=auth(lan))
    assert r0.status_code == 200 and r0.json()["next_seq"] == 1

    # Trưởng nhóm xóa Lan khỏi nhóm
    assert client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(nam)).status_code == 204

    # 1. Lan không thể tạo track mới (route trả 404 qua get_membership; gọi trực tiếp service trả 403)
    assert client.post(f"/api/rooms/{code}/tracks", json={"mime": "audio/webm"}, headers=auth(lan)).status_code == 404
    with SessionLocal() as db:
        room_obj = room_service.get_room_by_code(db, code)
        lan_user = db.get(User, lan_id)
        with pytest.raises(HTTPException) as exc:
            room_service.create_track(db, room_obj, lan_user, "audio/webm", 0)
        assert exc.value.status_code == 403

    # 2. Lan không thể gửi thêm chunk (cả seq tiếp theo lẫn gửi lại seq cũ) → 403
    r_chunk1 = client.put(f"/api/room-tracks/{lan_tid}/chunks/1", content=b"3|5|Noi dung tiem nhiem.", headers=auth(lan))
    assert r_chunk1.status_code == 403
    assert "không còn là thành viên" in r_chunk1.json()["detail"]

    r_replay = client.put(f"/api/room-tracks/{lan_tid}/chunks/0", content=b"0|2|Chao moi nguoi.", headers=auth(lan))
    assert r_replay.status_code == 403

    # 3. Lan không thể gọi finish_track → 403, track không đổi trạng thái và không đẩy job
    r_fin = client.post(f"/api/room-tracks/{lan_tid}/finish", headers=auth(lan))
    assert r_fin.status_code == 403
    assert "không còn là thành viên" in r_fin.json()["detail"]

    with SessionLocal() as db:
        t = db.get(MeetingTrack, lan_tid)
        assert t.next_seq == 1
        assert t.size == len(b"0|2|Chao moi nguoi.")
        assert t.finished is False
        assert room_service.track_abspath(t).read_bytes() == b"0|2|Chao moi nguoi."
    assert fake_queue["late"] == []

    # 4. Ngay cả sau khi phòng đã kết thúc & finalized, người bị xóa vẫn KHÔNG thể bơm late-merge
    nam_tid = client.post(f"/api/rooms/{code}/tracks", json={"mime": "audio/webm"}, headers=auth(nam)).json()["track_id"]
    assert client.put(f"/api/room-tracks/{nam_tid}/chunks/0", content=b"0|2|Nam noi.", headers=auth(nam)).status_code == 200
    assert client.post(f"/api/room-tracks/{nam_tid}/finish", headers=auth(nam)).status_code == 200
    assert client.post(f"/api/rooms/{code}/end", headers=auth(nam)).status_code == 200

    with SessionLocal() as db:
        r = room_service.get_room_by_code(db, code)
        r.ended_at -= timedelta(seconds=get_settings().ROOM_UPLOAD_WAIT_SEC + 1)
        db.commit()
        room_service.reconcile(db)
        db.refresh(r)
        assert r.finalized is True

    assert client.put(f"/api/room-tracks/{lan_tid}/chunks/1", content=b"9|12|Late inject.", headers=auth(lan)).status_code == 403
    assert client.post(f"/api/room-tracks/{lan_tid}/finish", headers=auth(lan)).status_code == 403
    assert fake_queue["late"] == []


def test_append_chunk_after_finish_track_returns_409(client, fake_livekit, fake_queue):
    nam, _, ws = _setup(client)
    code = _open(client, nam, ws)["code"]
    assert client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam)).status_code == 200

    tid = client.post(f"/api/rooms/{code}/tracks", json={"mime": "audio/webm"}, headers=auth(nam)).json()["track_id"]
    assert client.put(f"/api/room-tracks/{tid}/chunks/0", content=b"AAAA", headers=auth(nam)).status_code == 200
    assert client.post(f"/api/room-tracks/{tid}/finish", headers=auth(nam)).status_code == 200

    # Sau khi đã finish_track, mọi lần append_chunk tiếp theo (cả seq mới lẫn seq cũ) đều bị từ chối 409
    r_next = client.put(f"/api/room-tracks/{tid}/chunks/1", content=b"BBBB", headers=auth(nam))
    assert r_next.status_code == 409
    assert "đã kết thúc" in r_next.json()["detail"]

    r_old = client.put(f"/api/room-tracks/{tid}/chunks/0", content=b"AAAA", headers=auth(nam))
    assert r_old.status_code == 409

    with SessionLocal() as db:
        t = db.get(MeetingTrack, tid)
        assert t.finished is True
        assert t.next_seq == 1
        assert t.size == 4
        assert room_service.track_abspath(t).read_bytes() == b"AAAA"
