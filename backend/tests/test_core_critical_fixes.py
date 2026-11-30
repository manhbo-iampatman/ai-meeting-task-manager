"""Test cho bản sửa lỗi NGHIÊM TRỌNG #2: chặn replay lời mời vào nhóm đã sử dụng."""

import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.models import Notification, WorkspaceMember
from tests.conftest import auth, register


def _setup_workspace(client: TestClient):
    owner = register(client, "owner@example.com", "Trưởng Nhóm")
    ws = client.post("/api/workspaces", json={"name": "Nhóm KLTN"}, headers=auth(owner)).json()
    return owner, ws


def test_kicked_member_cannot_rejoin_by_replaying_accepted_invite(client):
    owner, ws = _setup_workspace(client)
    lan = register(client, "lan@example.com", "Trần Thị Lan")
    lan_id = lan["_user"]["id"]

    # 1. Trưởng nhóm mời Lan → Lan chấp nhận vào nhóm
    assert (
        client.post(f"/api/workspaces/{ws['id']}/members", json={"email": "lan@example.com"}, headers=auth(owner)).status_code
        == 201
    )
    inv_id = client.get("/api/notifications", headers=auth(lan)).json()["items"][0]["id"]
    assert client.post(f"/api/notifications/{inv_id}/accept", headers=auth(lan)).status_code == 200
    assert client.get(f"/api/workspaces/{ws['id']}", headers=auth(lan)).status_code == 200

    owner_notes_before = client.get("/api/notifications", headers=auth(owner)).json()["items"]
    assert sum(1 for n in owner_notes_before if n["type"] == "invite_accepted") == 1

    # 2. Trưởng nhóm xóa Lan khỏi nhóm và đổi luôn mã mời
    assert client.delete(f"/api/workspaces/{ws['id']}/members/{lan_id}", headers=auth(owner)).status_code == 204
    assert client.post(f"/api/workspaces/{ws['id']}/invite-code", headers=auth(owner)).status_code == 200
    assert client.get(f"/api/workspaces/{ws['id']}", headers=auth(lan)).status_code == 404

    # 3. Lan gọi lại API chấp nhận lời mời cũ → phải bị chặn 409, KHÔNG được thêm lại vào nhóm
    r_replay = client.post(f"/api/notifications/{inv_id}/accept", headers=auth(lan))
    assert r_replay.status_code == 409
    assert client.get(f"/api/workspaces/{ws['id']}", headers=auth(lan)).status_code == 404
    with SessionLocal() as db:
        assert db.get(WorkspaceMember, (ws["id"], lan_id)) is None

    # Không phát sinh thêm thông báo invite_accepted nào cho trưởng nhóm
    owner_notes_after = client.get("/api/notifications", headers=auth(owner)).json()["items"]
    assert sum(1 for n in owner_notes_after if n["type"] == "invite_accepted") == 1


def test_kicked_member_cannot_replay_invite_resolved_by_join_code(client):
    owner, ws = _setup_workspace(client)
    minh = register(client, "minh@example.com", "Lê Quang Minh")
    minh_id = minh["_user"]["id"]

    # Gửi lời mời email → Minh vào nhóm bằng link mã mời (tự đánh dấu lời mời thành "accepted")
    assert (
        client.post(f"/api/workspaces/{ws['id']}/members", json={"email": "minh@example.com"}, headers=auth(owner)).status_code
        == 201
    )
    inv_id = client.get("/api/notifications", headers=auth(minh)).json()["items"][0]["id"]
    assert client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(minh)).status_code == 200

    # Trưởng nhóm xóa Minh khỏi nhóm → Minh thử replay lời mời cũ → phải bị 409
    assert client.delete(f"/api/workspaces/{ws['id']}/members/{minh_id}", headers=auth(owner)).status_code == 204
    r_replay = client.post(f"/api/notifications/{inv_id}/accept", headers=auth(minh))
    assert r_replay.status_code == 409
    assert client.get(f"/api/workspaces/{ws['id']}", headers=auth(minh)).status_code == 404

    # Tự rời nhóm rồi replay cũng phải bị 409
    duy = register(client, "duy@example.com", "Phạm Đức Duy")
    assert (
        client.post(f"/api/workspaces/{ws['id']}/members", json={"email": "duy@example.com"}, headers=auth(owner)).status_code
        == 201
    )
    duy_inv_id = client.get("/api/notifications", headers=auth(duy)).json()["items"][0]["id"]
    assert client.post(f"/api/notifications/{duy_inv_id}/accept", headers=auth(duy)).status_code == 200
    assert client.delete(f"/api/workspaces/{ws['id']}/members/{duy['_user']['id']}", headers=auth(duy)).status_code == 204
    assert client.post(f"/api/notifications/{duy_inv_id}/accept", headers=auth(duy)).status_code == 409
    assert client.get(f"/api/workspaces/{ws['id']}", headers=auth(duy)).status_code == 404


def test_non_pending_invite_statuses_rejected_on_accept_and_decline(client):
    owner, ws = _setup_workspace(client)
    lan = register(client, "lan@example.com", "Trần Thị Lan")
    lan_id = lan["_user"]["id"]

    for bad_status in ("expired", "cancelled", "unknown", None):
        payload = {
            "workspace_id": ws["id"],
            "workspace_name": ws["name"],
            "inviter_id": owner["_user"]["id"],
            "inviter_name": owner["_user"]["full_name"],
        }
        if bad_status is not None:
            payload["status"] = bad_status
        with SessionLocal() as db:
            n = Notification(user_id=lan_id, type="workspace_invite", payload=payload)
            db.add(n)
            db.commit()
            nid = n.id

        assert client.post(f"/api/notifications/{nid}/accept", headers=auth(lan)).status_code == 409
        assert client.post(f"/api/notifications/{nid}/decline", headers=auth(lan)).status_code == 409

    assert client.get(f"/api/workspaces/{ws['id']}", headers=auth(lan)).status_code == 404

    # Từ chối lời mời pending → decline lại lần 2 là idempotent 200, còn accept bị 409
    assert (
        client.post(f"/api/workspaces/{ws['id']}/members", json={"email": "lan@example.com"}, headers=auth(owner)).status_code
        == 201
    )
    pending_id = client.get("/api/notifications", headers=auth(lan)).json()["items"][0]["id"]
    assert client.post(f"/api/notifications/{pending_id}/decline", headers=auth(lan)).status_code == 200
    assert client.post(f"/api/notifications/{pending_id}/decline", headers=auth(lan)).status_code == 200
    assert client.post(f"/api/notifications/{pending_id}/accept", headers=auth(lan)).status_code == 409


def test_double_click_accept_while_still_member_is_idempotent(client):
    owner, ws = _setup_workspace(client)
    lan = register(client, "lan@example.com", "Trần Thị Lan")

    assert (
        client.post(f"/api/workspaces/{ws['id']}/members", json={"email": "lan@example.com"}, headers=auth(owner)).status_code
        == 201
    )
    inv_id = client.get("/api/notifications", headers=auth(lan)).json()["items"][0]["id"]

    # 1. Bấm đúp đồng thời 2 luồng → cả hai 200, chỉ 1 thông báo invite_accepted
    barrier = threading.Barrier(2, timeout=5)

    def do_accept():
        with TestClient(app) as c:
            barrier.wait()
            r = c.post(f"/api/notifications/{inv_id}/accept", headers=auth(lan))
            return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(do_accept) for _ in range(2)]
        results = [f.result() for f in futs]

    assert [code for code, _ in results] == [200, 200]
    assert all(body == {"ok": True, "workspace_id": ws["id"]} for _, body in results)

    # 2. Gọi lại tuần tự khi vẫn là thành viên → vẫn trả 200 idempotent, decline bị 409
    r_again = client.post(f"/api/notifications/{inv_id}/accept", headers=auth(lan))
    assert r_again.status_code == 200 and r_again.json() == {"ok": True, "workspace_id": ws["id"]}
    assert client.post(f"/api/notifications/{inv_id}/decline", headers=auth(lan)).status_code == 409

    owner_notes = client.get("/api/notifications", headers=auth(owner)).json()["items"]
    assert sum(1 for n in owner_notes if n["type"] == "invite_accepted") == 1
