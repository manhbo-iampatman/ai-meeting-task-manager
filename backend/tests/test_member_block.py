"""Lỗi nặng #2 (rà soát 01/12): người bị trưởng nhóm XÓA vẫn vào lại nhóm bằng link mời / link phòng họp cũ.

Sau khi sửa: nhóm có danh sách chặn. Bị xóa → không vào lại bằng link mời, link phòng đang mở, kể cả phòng
mở sau này. Trưởng nhóm mời lại bằng email → được vào (Chấp nhận hoặc bấm link) và tự gỡ chặn.
"""

import pytest

from app.core import livekit as lk
from app.core.database import SessionLocal
from app.models import Workspace, WorkspaceMember
from app.services import block_service
from tests.conftest import auth, register
from tests.test_rooms import FakeLiveKit, _open, _setup


@pytest.fixture(autouse=True)
def fake_livekit(monkeypatch):
    fake = FakeLiveKit()
    monkeypatch.setattr(lk, "get_livekit", lambda: fake)
    return fake


def _blocked(ws_id: int) -> list[int]:
    with SessionLocal() as db:
        return list(db.get(Workspace, ws_id).blocked_user_ids or [])


def _is_member(ws_id: int, user_id: int) -> bool:
    with SessionLocal() as db:
        return db.get(WorkspaceMember, (ws_id, user_id)) is not None


def _kick(client, owner, ws, user) -> None:
    r = client.delete(f"/api/workspaces/{ws['id']}/members/{user['_user']['id']}", headers=auth(owner))
    assert r.status_code == 204, r.text


def _reinvite(client, owner, ws, email: str) -> int:
    r = client.post(f"/api/workspaces/{ws['id']}/members", json={"email": email}, headers=auth(owner))
    assert r.status_code == 201, r.text
    return r.json()["pending_invites"][0]["id"]


def test_kicked_user_cannot_rejoin_with_old_invite_link(client):
    nam, lan, ws = _setup(client)
    lan_id = lan["_user"]["id"]
    _kick(client, nam, ws, lan)
    assert _blocked(ws["id"]) == [lan_id]

    r = client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(lan))
    assert r.status_code == 403
    assert "mời lại bằng email" in r.json()["detail"]
    assert not _is_member(ws["id"], lan_id)


def test_kicked_user_cannot_enter_a_room_opened_later(client):
    """Trước đây chỉ phòng ĐANG MỞ lúc xóa mới chặn; phòng mở sau đó vẫn là "cửa sau" vào lại nhóm."""
    nam, lan, ws = _setup(client)
    _kick(client, nam, ws, lan)
    code = _open(client, nam, ws)["code"]  # phòng mở SAU khi xóa

    r = client.post(f"/api/rooms/{code}/join", headers=auth(lan))
    assert r.status_code == 403
    assert "không vào được phòng họp" in r.json()["detail"]
    assert not _is_member(ws["id"], lan["_user"]["id"])


def test_member_who_left_by_themself_is_not_blocked(client):
    nam, lan, ws = _setup(client)
    lan_id = lan["_user"]["id"]
    assert client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(lan)).status_code == 204
    assert _blocked(ws["id"]) == []

    r = client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(lan))
    assert r.status_code == 200
    assert _is_member(ws["id"], lan_id)


def test_reinvite_by_email_then_accept_unblocks(client):
    nam, lan, ws = _setup(client)
    lan_id = lan["_user"]["id"]
    _kick(client, nam, ws, lan)
    _reinvite(client, nam, ws, "lan@example.com")

    inv_id = client.get("/api/notifications", headers=auth(lan)).json()["items"][0]["id"]
    assert client.post(f"/api/notifications/{inv_id}/accept", headers=auth(lan)).status_code == 200
    assert _is_member(ws["id"], lan_id)
    assert _blocked(ws["id"]) == []


def test_reinvited_user_may_use_invite_link_and_is_unblocked(client):
    nam, lan, ws = _setup(client)
    lan_id = lan["_user"]["id"]
    _kick(client, nam, ws, lan)
    _reinvite(client, nam, ws, "lan@example.com")

    r = client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(lan))
    assert r.status_code == 200, r.text
    assert _is_member(ws["id"], lan_id)
    assert _blocked(ws["id"]) == []
    # Lời mời được đóng lại (không còn treo "đang chờ")
    invite = client.get("/api/notifications", headers=auth(lan)).json()["items"][0]
    assert invite["payload"]["status"] == "accepted"


def test_reinvited_user_may_enter_room_link_and_is_unblocked(client):
    nam, lan, ws = _setup(client)
    lan_id = lan["_user"]["id"]
    code = _open(client, nam, ws)["code"]
    _kick(client, nam, ws, lan)  # bị ghi cả vào danh sách cũ của phòng đang mở
    _reinvite(client, nam, ws, "lan@example.com")

    r = client.post(f"/api/rooms/{code}/join", headers=auth(lan))
    assert r.status_code == 200, r.text
    assert r.json()["joined_workspace"] is True
    assert _is_member(ws["id"], lan_id)
    assert _blocked(ws["id"]) == []


def test_declined_reinvite_keeps_block(client):
    nam, lan, ws = _setup(client)
    _kick(client, nam, ws, lan)
    _reinvite(client, nam, ws, "lan@example.com")
    inv_id = client.get("/api/notifications", headers=auth(lan)).json()["items"][0]["id"]
    assert client.post(f"/api/notifications/{inv_id}/decline", headers=auth(lan)).status_code == 200

    r = client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(lan))
    assert r.status_code == 403


def test_block_is_per_workspace(client):
    nam, lan, ws = _setup(client)
    _kick(client, nam, ws, lan)
    other = client.post("/api/workspaces", json={"name": "Nhóm khác"}, headers=auth(nam)).json()
    r = client.post("/api/workspaces/join", json={"invite_code": other["invite_code"]}, headers=auth(lan))
    assert r.status_code == 200


def test_kicked_twice_is_listed_once(client):
    nam, lan, ws = _setup(client)
    lan_id = lan["_user"]["id"]
    _kick(client, nam, ws, lan)
    with SessionLocal() as db:
        block_service.block(db, ws["id"], lan_id)
        block_service.block(db, ws["id"], lan_id)
        db.commit()
    assert _blocked(ws["id"]) == [lan_id]


def test_new_user_still_joins_by_link(client):
    nam, lan, ws = _setup(client)
    _kick(client, nam, ws, lan)
    minh = register(client, "minh@example.com", "Lê Văn Minh")
    r = client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(minh))
    assert r.status_code == 200


# --- Cờ `blocked` trong thông tin phòng (thử 24/12, mục A7) ---
# Trước đây người bị xóa mở link phòng vẫn thấy màn hình chờ ghi "Bấm Vào phòng là bạn được thêm vào nhóm",
# bấm rồi mới bị từ chối. Giờ máy chủ báo trước để giao diện hiện thẳng câu từ chối.


def _room_info(client, user, code: str) -> dict:
    r = client.get(f"/api/rooms/{code}", headers=auth(user))
    assert r.status_code == 200, r.text
    return r.json()


def test_room_info_tells_kicked_user_they_are_blocked(client):
    nam, lan, ws = _setup(client)
    code = _open(client, nam, ws)["code"]
    assert _room_info(client, lan, code)["blocked"] is False  # đang là thành viên

    _kick(client, nam, ws, lan)
    info = _room_info(client, lan, code)
    assert info["is_member"] is False and info["blocked"] is True
    assert _room_info(client, nam, code)["blocked"] is False  # người khác trong nhóm không bị ảnh hưởng


def test_room_info_blocked_also_for_a_room_opened_later(client):
    nam, lan, ws = _setup(client)
    _kick(client, nam, ws, lan)
    code = _open(client, nam, ws)["code"]  # phòng mở SAU khi xóa
    assert _room_info(client, lan, code)["blocked"] is True


def test_room_info_blocked_agrees_with_join(client):
    """Cờ `blocked` phải khớp với việc bấm "Vào phòng" có bị từ chối không — kể cả khi đã được mời lại."""
    nam, lan, ws = _setup(client)
    code = _open(client, nam, ws)["code"]
    _kick(client, nam, ws, lan)
    assert _room_info(client, lan, code)["blocked"] is True
    assert client.post(f"/api/rooms/{code}/join", headers=auth(lan)).status_code == 403

    _reinvite(client, nam, ws, "lan@example.com")  # có lời mời đang chờ → vào được, không còn báo chặn
    assert _room_info(client, lan, code)["blocked"] is False
    assert client.post(f"/api/rooms/{code}/join", headers=auth(lan)).status_code == 200
    assert _room_info(client, lan, code)["blocked"] is False


def test_room_info_not_blocked_for_outsider_or_member_who_left_by_themself(client):
    nam, lan, ws = _setup(client)
    code = _open(client, nam, ws)["code"]
    lan_id = lan["_user"]["id"]
    assert client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(lan)).status_code == 204
    info = _room_info(client, lan, code)
    assert info["is_member"] is False and info["blocked"] is False  # tự rời nhóm → link phòng vẫn dùng được

    minh = register(client, "minh@example.com", "Lê Văn Minh")
    info = _room_info(client, minh, code)
    assert info["is_member"] is False and info["blocked"] is False  # người lạ có link → vào được như trước
