"""Tests cho các bản vá bảo mật S2, S3 và S6:
- S2: Postgres & Redis trong docker-compose.yml chỉ bind 127.0.0.1 (chống RCE Redis/RQ và lộ DB trong LAN).
- S3: Chống Google OAuth Pre-Account Takeover (vô hiệu hóa mật khẩu cũ + thu hồi mọi JWT & WebSocket cũ).
- S6: Không đưa Google OAuth access_token lên URL query string và che bí mật trên logger httpx/httpcore/uvicorn.
"""

import logging
import re
from pathlib import Path

import httpx
import pytest
import uvicorn.logging
from starlette.websockets import WebSocketDisconnect

from app.core import google_auth, log_redact, realtime as rt
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.security import (
    create_access_token,
    create_scoped_token,
    decode_access_token,
    decode_access_token_claims,
    password_version,
    verify_password_version,
)
from app.models import User
from tests.conftest import auth, register

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------- S2: docker-compose.yml chỉ mở Postgres & Redis trên 127.0.0.1 ----------


def _service_ports(compose_text: str, service_name: str) -> list[str]:
    """Đọc các mục dưới khối `ports:` của một service trong docker-compose.yml (không cần PyYAML)."""
    lines = compose_text.splitlines()
    in_service = False
    in_ports = False
    ports: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 2 and stripped.endswith(":"):
            in_service = stripped[:-1] == service_name
            in_ports = False
            continue
        if in_service:
            if indent == 4 and stripped.startswith("ports:"):
                in_ports = True
                continue
            if indent <= 4:
                in_ports = False
                continue
            if in_ports and stripped.startswith("- "):
                val = stripped[2:].split("#", 1)[0].strip().strip('"').strip("'")
                ports.append(val)
    return ports


def test_s2_docker_compose_binds_postgres_and_redis_to_loopback_only():
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    pg_ports = _service_ports(compose, "postgres")
    redis_ports = _service_ports(compose, "redis")
    livekit_ports = _service_ports(compose, "livekit")

    assert pg_ports == ["127.0.0.1:5433:5432"]
    assert redis_ports == ["127.0.0.1:6379:6379"]
    # Không được còn dòng mở 0.0.0.0 cho cổng 5433 hoặc 6379
    assert not re.search(r'["\']5433:5432["\']', compose)
    assert not re.search(r'["\']6379:6379["\']', compose)
    # LiveKit vẫn giữ nguyên cổng cho họp LAN
    assert "7880:7880" in livekit_ports


# ---------- S3: Chống Google OAuth Pre-Account Takeover ----------


def test_s3_password_version_and_token_claims_unit():
    from datetime import timedelta

    pv1 = password_version("$2b$12$firsthash")
    pv2 = password_version("$2b$12$secondhash")
    pv_google = password_version(google_auth.GOOGLE_ONLY_PASSWORD_HASH)

    assert len(pv1) == 16 and all(c in "0123456789abcdef" for c in pv1)
    assert pv1 == password_version("$2b$12$firsthash")  # tất định
    assert len({pv1, pv2, pv_google}) == 3

    assert verify_password_version(pv1, "$2b$12$firsthash") is True
    assert verify_password_version(pv1, google_auth.GOOGLE_ONLY_PASSWORD_HASH) is False
    assert verify_password_version(None, "$2b$12$firsthash") is False
    assert verify_password_version("", google_auth.GOOGLE_ONLY_PASSWORD_HASH) is False

    tok_with_pv = create_access_token(42, "$2b$12$firsthash")
    assert decode_access_token(tok_with_pv) == 42
    assert decode_access_token_claims(tok_with_pv) == (42, pv1)

    tok_without_pv = create_access_token(42)
    assert decode_access_token(tok_without_pv) == 42
    assert decode_access_token_claims(tok_without_pv) == (42, None)

    # Vé scoped (nghe ghi âm) không bao giờ được nhận nhầm là access token
    scoped = create_scoped_token(42, "audio", timedelta(minutes=5), mid=1)
    assert decode_access_token_claims(scoped) is None


def test_s3_google_login_neutralizes_pre_registered_attacker_account(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "GOOGLE_CLIENT_ID", "cid-s3.apps.googleusercontent.com")
    monkeypatch.setattr(
        google_auth,
        "verify_google_credential",
        lambda cred, cid=None: google_auth.GoogleUser(
            email="victim@gmail.com",
            full_name="Nạn Nhân",
            avatar_url="https://lh3.googleusercontent.com/a/victim",
        ),
    )

    published: list[tuple[str, dict]] = []
    monkeypatch.setattr(rt, "publish_event", lambda room, msg: published.append((room, msg)))

    # 1. Kẻ tấn công đăng ký trước email của nạn nhân bằng mật khẩu và lấy JWT 7 ngày
    attacker = register(client, "victim@gmail.com", "Tên Giả", password="attacker-password-123")
    victim_id = attacker["_user"]["id"]
    attacker_jwt = attacker["Authorization"].split()[1]

    # Kẻ tấn công tạo nhóm + bảng và mở sẵn kết nối WebSocket
    ws = client.post("/api/workspaces", json={"name": "Nhóm Bẫy"}, headers=auth(attacker)).json()
    board_id = ws["boards"][0]["id"]
    assert client.get("/api/auth/me", headers=auth(attacker)).status_code == 200

    # JWT kiểu cũ không có `pv` (giả lập vé phát trước bản vá)
    legacy_jwt = create_access_token(victim_id)

    with (
        client.websocket_connect(f"/api/ws/workspaces/{ws['id']}") as ws_attacker_workspace,
        client.websocket_connect(f"/api/ws/boards/{board_id}") as ws_attacker_board,
    ):
        for sock in (ws_attacker_workspace, ws_attacker_board):
            sock.send_json({"type": "auth", "token": attacker_jwt})
            assert sock.receive_json() == {"type": "auth_ok"}

        # 2. Nạn nhân thật bấm "Tiếp tục với Google"
        r_victim_1 = client.post("/api/auth/google", json={"credential": "valid-google-cred-1"})
        assert r_victim_1.status_code == 200, r_victim_1.text
        victim_jwt_1 = r_victim_1.json()["access_token"]
        victim_headers_1 = {"Authorization": f"Bearer {victim_jwt_1}"}

        # Mật khẩu trong CSDL phải bị ghi đè sang GOOGLE_ONLY_PASSWORD_HASH
        with SessionLocal() as db:
            user = db.get(User, victim_id)
            assert user is not None
            assert user.password_hash == google_auth.GOOGLE_ONLY_PASSWORD_HASH

        # 3. Các kết nối WebSocket ĐANG MỞ của kẻ tấn công bị ngắt ngay (1008) và phát _evict_user qua Redis
        evict_msg = {"type": rt.EVICT_USER_EVENT, "user_id": victim_id}
        assert (rt.workspace_room(ws["id"]), evict_msg) in published
        assert (rt.board_room(board_id), evict_msg) in published

        for sock in (ws_attacker_workspace, ws_attacker_board):
            with pytest.raises(WebSocketDisconnect) as exc_info:
                sock.receive_json()
            assert exc_info.value.code == 1008

    # 4. Mật khẩu kẻ tấn công đặt trước đó vĩnh viễn bị từ chối (401)
    r_pw = client.post(
        "/api/auth/login",
        json={"email": "victim@gmail.com", "password": "attacker-password-123"},
    )
    assert r_pw.status_code == 401

    # 5. JWT 7 ngày của kẻ tấn công (và cả JWT cũ thiếu `pv`) bị từ chối 401 trên HTTP
    assert client.get("/api/auth/me", headers=auth(attacker)).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {legacy_jwt}"}).status_code == 401

    # 6. JWT của kẻ tấn công (và JWT thiếu `pv`) bị đóng 1008 khi mở lại WebSocket (cả workspace lẫn board)
    for url in (f"/api/ws/workspaces/{ws['id']}", f"/api/ws/boards/{board_id}"):
        for bad_tok in (attacker_jwt, legacy_jwt):
            with client.websocket_connect(url) as sock:
                sock.send_json({"type": "auth", "token": bad_tok})
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    sock.receive_json()
                assert exc_info.value.code == 1008

    # 7. JWT Google của nạn nhân hoạt động bình thường trên HTTP và WebSocket
    assert client.get("/api/auth/me", headers=victim_headers_1).status_code == 200
    published.clear()

    with client.websocket_connect(f"/api/ws/workspaces/{ws['id']}") as ws_victim_device1:
        ws_victim_device1.send_json({"type": "auth", "token": victim_jwt_1})
        assert ws_victim_device1.receive_json() == {"type": "auth_ok"}

        # 8. Nạn nhân đăng nhập Google lần thứ 2 (thiết bị khác) KHÔNG được xoay password_hash
        #    và KHÔNG được làm mất hiệu lực JWT/WebSocket của thiết bị thứ nhất
        r_victim_2 = client.post("/api/auth/google", json={"credential": "valid-google-cred-2"})
        assert r_victim_2.status_code == 200
        victim_jwt_2 = r_victim_2.json()["access_token"]
        victim_headers_2 = {"Authorization": f"Bearer {victim_jwt_2}"}

        assert published == []  # không phát sự kiện đuổi phiên khi đăng nhập Google lặp lại
        assert client.get("/api/auth/me", headers=victim_headers_1).status_code == 200
        assert client.get("/api/auth/me", headers=victim_headers_2).status_code == 200

        # WebSocket của thiết bị 1 vẫn sống bình thường
        import asyncio

        asyncio.run(rt.manager.broadcast(rt.workspace_room(ws["id"]), {"type": "ping_ok"}))
        assert ws_victim_device1.receive_json() == {"type": "ping_ok"}

    # Cả 2 JWT Google đều mở WebSocket mới bình thường
    for tok in (victim_jwt_1, victim_jwt_2):
        with client.websocket_connect(f"/api/ws/boards/{board_id}") as sock:
            sock.send_json({"type": "auth", "token": tok})
            assert sock.receive_json() == {"type": "auth_ok"}


# ---------- S6: Không lộ Google OAuth access_token qua URL / log httpx & httpcore ----------


def test_s6_verify_google_access_token_uses_post_body_never_url_query(monkeypatch):
    cid = "cid-s6.apps.googleusercontent.com"
    secret_token = "ya29.a0SuperSecretGoogleOAuthToken_12345"
    seen_post: list[tuple[str, dict]] = []
    seen_get: list[tuple[str, dict]] = []

    class FakeResp:
        def __init__(self, status_code: int, body: dict):
            self.status_code = status_code
            self._body = body

        def json(self):
            return self._body

    def fake_post(url, **kwargs):
        seen_post.append((url, kwargs))
        return FakeResp(200, {"aud": cid, "email": "s6@gmail.com", "email_verified": "true"})

    def fake_get(url, **kwargs):
        seen_get.append((url, kwargs))
        return FakeResp(200, {"email": "s6@gmail.com", "email_verified": True, "name": "Người Dùng S6"})

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(httpx, "get", fake_get)

    user = google_auth.verify_google_access_token(secret_token, cid)
    assert user.email == "s6@gmail.com"
    assert user.full_name == "Người Dùng S6"

    # tokeninfo PHẢI gọi bằng POST với form body `data`, tuyệt đối không đặt token lên URL hay `params`
    assert len(seen_post) == 1
    post_url, post_kwargs = seen_post[0]
    assert post_url == "https://oauth2.googleapis.com/tokeninfo"
    assert secret_token not in post_url
    assert "params" not in post_kwargs
    assert post_kwargs.get("data") == {"access_token": secret_token}

    # userinfo chỉ dùng Authorization header, không đặt token trên URL hay `params`
    assert len(seen_get) == 1
    get_url, get_kwargs = seen_get[0]
    assert get_url == "https://openidconnect.googleapis.com/v1/userinfo"
    assert secret_token not in get_url
    assert "params" not in get_kwargs
    assert get_kwargs.get("headers") == {"Authorization": f"Bearer {secret_token}"}


def test_s6_log_redact_masks_oauth_params_and_bearer_on_httpx_httpcore_and_uvicorn():
    import app.main  # noqa: F401 — bảo đảm log_redact.install() đã chạy

    # 1. Các tham số có dấu gạch dưới (access_token, id_token, refresh_token), token, ticket và Bearer
    assert (
        log_redact.redact(
            'HTTP Request: GET https://oauth2.googleapis.com/tokeninfo?access_token=ya29.secret_1&foo=1 "HTTP/1.1 200 OK"'
        )
        == 'HTTP Request: GET https://oauth2.googleapis.com/tokeninfo?access_token=***&foo=1 "HTTP/1.1 200 OK"'
    )
    assert (
        log_redact.redact("cb?id_token=eyJ.a.b&refresh_token=1//0g_xyz&token=t1&ticket=tk2")
        == "cb?id_token=***&refresh_token=***&token=***&ticket=***"
    )
    assert (
        log_redact.redact("Authorization: Bearer ya29.super-secret-bearer")
        == "Authorization: Bearer ***"
    )
    assert (
        log_redact.redact("[(b'authorization', b'Bearer eyJabc.def.ghi')]")
        == "[(b'authorization', b'Bearer ***')]"
    )
    # Không làm hỏng các khóa thông thường không phải token bí mật
    assert log_redact.redact("GET /api/boards/1?mytoken=ok&page=2") == "GET /api/boards/1?mytoken=ok&page=2"

    # 2. Filter phải được gắn trên httpx, httpcore (và các logger con) lẫn uvicorn.*
    for name in ("httpx", "httpcore", "httpcore.http11", "httpcore.connection", "uvicorn.access", "uvicorn.error"):
        logger = logging.getLogger(name)
        assert any(isinstance(f, log_redact.RedactSecretsFilter) for f in logger.filters), f"Missing filter on {name}"

    # 3. Mô phỏng chính xác bản ghi INFO mà httpx phát ra với đối tượng httpx.URL chứa access_token=
    httpx_logger = logging.getLogger("httpx")
    rec_httpx = logging.LogRecord(
        "httpx",
        logging.INFO,
        __file__,
        1,
        'HTTP Request: %s %s "%s %d %s"',
        (
            "GET",
            httpx.URL("https://oauth2.googleapis.com/tokeninfo?access_token=ya29.leaked-secret"),
            "HTTP/1.1",
            200,
            "OK",
        ),
        None,
    )
    assert httpx_logger.filter(rec_httpx)
    rendered = rec_httpx.getMessage()
    assert "ya29.leaked-secret" not in rendered
    assert "access_token=***" in rendered

    # 4. Mô phỏng log httpcore chứa header Authorization: Bearer ... và placeholder %s
    httpcore_logger = logging.getLogger("httpcore.http11")
    rec_httpcore = logging.LogRecord(
        "httpcore.http11",
        logging.DEBUG,
        __file__,
        1,
        "send_request_headers.started headers=%r",
        ([(b"authorization", b"Bearer ya29.header-secret")],),
        None,
    )
    assert httpcore_logger.filter(rec_httpcore)
    rendered_core = rec_httpcore.getMessage()
    assert "ya29.header-secret" not in rendered_core
    assert "Bearer ***" in rendered_core

    rec_split_bearer = logging.LogRecord(
        "httpx", logging.INFO, __file__, 1, "Authorization: Bearer %s", ("ya29.split-secret",), None
    )
    assert httpx_logger.filter(rec_split_bearer)
    assert rec_split_bearer.getMessage() == "Authorization: Bearer ***"

    # 5. Vẫn tương thích hoàn toàn với uvicorn AccessFormatter 5-tuple
    fmt = uvicorn.logging.AccessFormatter(fmt='%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False)
    rec_uv = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", "/cb?access_token=ya29.uv-secret&ok=1", "1.1", 200),
        None,
    )
    assert logging.getLogger("uvicorn.access").filter(rec_uv)
    assert isinstance(rec_uv.args, tuple) and len(rec_uv.args) == 5
    formatted_uv = fmt.format(rec_uv)
    assert "ya29.uv-secret" not in formatted_uv and "access_token=***" in formatted_uv
