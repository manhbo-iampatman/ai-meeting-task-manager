from tests.conftest import auth, register


def test_weak_jwt_secret_refuses_to_start():
    import pytest

    from app.core.security import check_jwt_secret

    for weak in ("", "change-me", "doi-chuoi-nay-thanh-chuoi-ngau-nhien", "ngan-qua-31-ky-tu-xxxxxxxxxxxxx"):
        with pytest.raises(RuntimeError, match="JWT_SECRET"):
            check_jwt_secret(weak)
    check_jwt_secret("x" * 32)  # đủ 32 ký tự → chạy bình thường


def test_register_login_me(client):
    h = register(client, "nam@example.com", "Nguyễn Văn Nam")
    r = client.get("/api/auth/me", headers=auth(h))
    assert r.status_code == 200
    assert r.json()["full_name"] == "Nguyễn Văn Nam"

    r = client.post("/api/auth/login", json={"email": "NAM@example.com", "password": "matkhau123"})
    assert r.status_code == 200
    assert r.json()["access_token"]


def test_duplicate_email(client):
    register(client, "a@example.com")
    r = client.post("/api/auth/register", json={"email": "A@example.com", "password": "matkhau123", "full_name": "X"})
    assert r.status_code == 409


def test_wrong_password_and_no_token(client):
    register(client, "b@example.com")
    r = client.post("/api/auth/login", json={"email": "b@example.com", "password": "sai-mat-khau"})
    assert r.status_code == 401
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer abc.def.ghi"}).status_code == 401


def test_password_is_hashed(client):
    from sqlalchemy import select

    from app.core.database import SessionLocal
    from app.models import User

    register(client, "c@example.com", password="matkhau123")
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == "c@example.com"))
        assert u.password_hash != "matkhau123"
        assert u.password_hash.startswith("$2")  # định dạng bcrypt


def test_login_blocked_after_5_wrong_passwords(client):
    register(client, "d@example.com")
    wrong = {"email": "d@example.com", "password": "sai-mat-khau"}
    for _ in range(5):
        assert client.post("/api/auth/login", json=wrong).status_code == 401
    r = client.post("/api/auth/login", json=wrong)
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert "15 phút" in r.json()["detail"]
    # Đang bị chặn thì gõ ĐÚNG cũng bị từ chối (kẻ dò không biết lúc nào trúng)
    right = {"email": "D@example.com", "password": "matkhau123"}
    assert client.post("/api/auth/login", json=right).status_code == 429
    # Tài khoản khác không bị ảnh hưởng
    register(client, "e@example.com")
    assert client.post("/api/auth/login", json={"email": "e@example.com", "password": "matkhau123"}).status_code == 200


def test_login_limiter_rules():
    from app.core.rate_limit import LoginLimiter

    now = [0.0]
    lim = LoginLimiter(max_fails=5, window_sec=900, block_sec=900, clock=lambda: now[0])
    # Sai 4 lần, đăng nhập đúng → xóa bộ đếm, sai tiếp 4 lần vẫn chưa bị chặn
    for _ in range(4):
        lim.record_failure("a@x.com", "1.1.1.1")
    lim.record_success("a@x.com", "1.1.1.1")
    for _ in range(4):
        lim.record_failure("a@x.com", "1.1.1.1")
    assert lim.retry_after("a@x.com", "1.1.1.1") == 0
    # Lần sai thứ 5 đến sau 15 phút → 4 lần sai cũ đã ra khỏi khung đếm, chỉ còn 1 lần → chưa chặn
    now[0] = 901
    lim.record_failure("a@x.com", "1.1.1.1")
    assert lim.retry_after("a@x.com", "1.1.1.1") == 0
    # Sai liền 5 lần → chặn 15 phút, chỉ chặn đúng cặp (email, IP) đó
    for _ in range(5):
        lim.record_failure("b@x.com", "1.1.1.1")
    assert lim.retry_after("B@x.com", "1.1.1.1") == 900
    assert lim.retry_after("b@x.com", "2.2.2.2") == 0  # máy khác vẫn đăng nhập được
    now[0] += 900
    assert lim.retry_after("b@x.com", "1.1.1.1") == 0  # hết 15 phút → mở chặn


def test_google_auth_config_and_disabled_when_empty(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "GOOGLE_CLIENT_ID", "")
    r = client.get("/api/auth/config")
    assert r.status_code == 200
    assert r.json() == {"google_client_id": None}

    r2 = client.post("/api/auth/google", json={"credential": "fake-google-id-token-12345"})
    assert r2.status_code == 503


def test_google_login_creates_and_links_existing_user(client, monkeypatch):
    from app.core import google_auth
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "GOOGLE_CLIENT_ID", "12345-test.apps.googleusercontent.com")
    assert client.get("/api/auth/config").json()["google_client_id"] == "12345-test.apps.googleusercontent.com"

    # 1. Người mới đăng nhập Google lần đầu → tự tạo tài khoản + lưu avatar, mật khẩu thường không đăng nhập được
    monkeypatch.setattr(
        google_auth,
        "verify_google_credential",
        lambda cred, cid=None: google_auth.GoogleUser(
            email="lan@gmail.com",
            full_name="Trần Thị Lan",
            avatar_url="https://lh3.googleusercontent.com/a/lan",
        ),
    )
    r = client.post("/api/auth/google", json={"credential": "valid-google-token-lan"})
    assert r.status_code == 200
    body = r.json()
    assert body["access_token"]
    assert body["user"]["email"] == "lan@gmail.com"
    assert body["user"]["full_name"] == "Trần Thị Lan"
    assert body["user"]["avatar_url"] == "https://lh3.googleusercontent.com/a/lan"

    # Tài khoản tạo qua Google chưa có mật khẩu riêng → thử đăng nhập mật khẩu phải trả 401 êm, không lỗi 500
    assert client.post("/api/auth/login", json={"email": "lan@gmail.com", "password": "!google-oauth"}).status_code == 401

    # 2. Tài khoản ĐÃ đăng ký bằng Email + Mật khẩu từ trước (đã đặt họ tên chuẩn) → bấm Google cùng email:
    #    đăng nhập chung vào đúng tài khoản đó, tự bổ sung avatar nhưng KHÔNG ghi đè họ tên đã đặt!
    h_minh = register(client, "minh@gmail.com", "Lê Quang Minh")
    monkeypatch.setattr(
        google_auth,
        "verify_google_credential",
        lambda cred, cid=None: google_auth.GoogleUser(
            email="minh@gmail.com",
            full_name="Minh Ken",  # nickname trên Gmail
            avatar_url="https://lh3.googleusercontent.com/a/minh",
        ),
    )
    r2 = client.post("/api/auth/google", json={"credential": "valid-google-token-minh"})
    assert r2.status_code == 200
    u2 = r2.json()["user"]
    assert u2["id"] == h_minh["_user"]["id"]
    assert u2["full_name"] == "Lê Quang Minh"  # giữ nguyên tên chuẩn!
    assert u2["avatar_url"] == "https://lh3.googleusercontent.com/a/minh"

    # 3. Token Google giả / hết hạn → 401
    def bad_verify(cred, cid=None):
        raise google_auth.GoogleAuthError("Phiên đăng nhập Google không hợp lệ")

    monkeypatch.setattr(google_auth, "verify_google_credential", bad_verify)
    assert client.post("/api/auth/google", json={"credential": "expired-google-token"}).status_code == 401


def test_verify_google_credential_unit(monkeypatch):
    """Kiểm tra trực tiếp các trường hợp bảo mật của hàm xác thực ID Token Google."""
    import pytest
    from google.oauth2 import id_token

    from app.core import google_auth

    # 1. Payload chuẩn → chuẩn hóa email chữ thường, cắt độ dài an toàn
    monkeypatch.setattr(
        id_token,
        "verify_oauth2_token",
        lambda token, req, audience=None, clock_skew_in_seconds=0: {
            "iss": "https://accounts.google.com",
            "aud": audience,
            "email": "  TranDucManh@Gmail.com ",
            "email_verified": True,
            "name": "  Trần Đức Mạnh  ",
            "picture": "https://lh3.googleusercontent.com/a/photo",
        },
    )
    u = google_auth.verify_google_credential("tok", "cid-123")
    assert (u.email, u.full_name, u.avatar_url) == (
        "tranducmanh@gmail.com",
        "Trần Đức Mạnh",
        "https://lh3.googleusercontent.com/a/photo",
    )

    # 2. Gmail không đặt `name` → tự lấy phần trước @ của email
    monkeypatch.setattr(
        id_token,
        "verify_oauth2_token",
        lambda token, req, audience=None, clock_skew_in_seconds=0: {
            "iss": "accounts.google.com",
            "email": "sinhvien01@gmail.com",
            "email_verified": True,
        },
    )
    assert google_auth.verify_google_credential("tok", "cid-123").full_name == "sinhvien01"

    # 3. Email chưa xác minh → từ chối
    monkeypatch.setattr(
        id_token,
        "verify_oauth2_token",
        lambda token, req, audience=None, clock_skew_in_seconds=0: {
            "iss": "https://accounts.google.com",
            "email": "unverified@gmail.com",
            "email_verified": False,
        },
    )
    with pytest.raises(google_auth.GoogleAuthError, match="xác minh"):
        google_auth.verify_google_credential("tok", "cid-123")

    # 4. Sai nguồn phát hành (`iss`) → từ chối
    monkeypatch.setattr(
        id_token,
        "verify_oauth2_token",
        lambda token, req, audience=None, clock_skew_in_seconds=0: {
            "iss": "https://evil.example.com",
            "email": "a@gmail.com",
            "email_verified": True,
        },
    )
    with pytest.raises(google_auth.GoogleAuthError, match="Nguồn"):
        google_auth.verify_google_credential("tok", "cid-123")

    # 5. Chữ ký sai / hết hạn (`ValueError` từ thư viện Google) → báo lỗi thân thiện
    def raise_invalid(*args, **kwargs):
        raise ValueError("Token expired")

    monkeypatch.setattr(id_token, "verify_oauth2_token", raise_invalid)
    with pytest.raises(google_auth.GoogleAuthError, match="hết hạn"):
        google_auth.verify_google_credential("tok", "cid-123")


def test_verify_google_access_token_and_route(client, monkeypatch):
    """Kiểm tra luồng nút bấm tùy chỉnh gửi `access_token` (`initTokenClient`) lên `/api/auth/google`."""
    import httpx
    import pytest

    from app.core import google_auth
    from app.core.config import get_settings

    cid = "cid-custom-btn.apps.googleusercontent.com"
    monkeypatch.setattr(get_settings(), "GOOGLE_CLIENT_ID", cid)

    class FakeResp:
        def __init__(self, status_code: int, body: dict):
            self.status_code = status_code
            self._body = body

        def json(self):
            return self._body

    # 1. Token hợp lệ + đúng `aud` → tạo tài khoản thành công (gửi access_token qua body POST, không đặt trên URL)
    def fake_post_ok(url, **kwargs):
        assert "tokeninfo" in url
        assert "params" not in kwargs
        assert kwargs.get("data") == {"access_token": "ya29.valid-google-access-token"}
        return FakeResp(200, {"aud": cid, "email": "custom@gmail.com", "email_verified": "true"})

    def fake_get_ok(url, **kwargs):
        assert "userinfo" in url
        return FakeResp(
            200,
            {
                "email": "custom@gmail.com",
                "email_verified": True,
                "name": "Phạm Thu Hà",
                "picture": "https://lh3.googleusercontent.com/a/ha",
            },
        )

    monkeypatch.setattr(httpx, "post", fake_post_ok)
    monkeypatch.setattr(httpx, "get", fake_get_ok)
    r = client.post("/api/auth/google", json={"access_token": "ya29.valid-google-access-token"})
    assert r.status_code == 200
    assert r.json()["user"]["email"] == "custom@gmail.com"
    assert r.json()["user"]["full_name"] == "Phạm Thu Hà"

    # 2. Token cấp cho ứng dụng KHÁC (`aud` lệch) → bị chặn chống giả mạo
    monkeypatch.setattr(
        httpx,
        "post",
        lambda url, **kw: FakeResp(200, {"aud": "other-app.apps.googleusercontent.com", "email": "x@gmail.com"}),
    )
    with pytest.raises(google_auth.GoogleAuthError, match="không thuộc"):
        google_auth.verify_google_access_token("ya29.stolen-token", cid)
    assert client.post("/api/auth/google", json={"access_token": "ya29.stolen-token"}).status_code == 401

    # 3. Gửi rỗng cả hai trường → 422
    assert client.post("/api/auth/google", json={}).status_code == 422


def test_google_user_rename_and_join_cloud_room_flow(client, monkeypatch):
    """Luồng thực tế từ A→Z: bạn bè đăng nhập Google → đổi họ tên chuẩn → bấm link vào phòng họp Cloud."""
    import jwt

    from app.core import google_auth, livekit as lk
    from app.core.config import get_settings

    # Giả lập phòng họp chạy trên LiveKit Cloud
    monkeypatch.setattr(get_settings(), "GOOGLE_CLIENT_ID", "cid-web.apps.googleusercontent.com")
    monkeypatch.setattr(get_settings(), "LIVEKIT_URL", "wss://meetflow-5xz44v1i.livekit.cloud")
    monkeypatch.setattr(get_settings(), "LIVEKIT_API_KEY", "API_CLOUD_KEY")
    monkeypatch.setattr(get_settings(), "LIVEKIT_API_SECRET", "SECRET_CLOUD_0123456789_ABCDEFGHIJKLMN")

    class CloudFakeLK:
        def create_room(self, name, metadata):
            pass

        def participant_ids(self, name):
            return []

        def set_metadata(self, name, metadata):
            pass

        def delete_room(self, name):
            pass

    monkeypatch.setattr(lk, "get_livekit", lambda: CloudFakeLK())

    # Chủ phòng tạo nhóm + mở phòng
    host = register(client, "host@example.com", "Trần Đức Mạnh")
    ws_id = client.post("/api/workspaces", json={"name": "Nhóm KLTN"}, headers=auth(host)).json()["id"]
    room_code = client.post(f"/api/workspaces/{ws_id}/room", json={"title": "Họp thử"}, headers=auth(host)).json()["code"]

    # Bạn bè mở link → đăng nhập bằng Google lần đầu (tên trên Gmail đang là nickname "Minh Ken")
    monkeypatch.setattr(
        google_auth,
        "verify_google_credential",
        lambda cred, cid=None: google_auth.GoogleUser(
            email="friend@gmail.com",
            full_name="Minh Ken",
            avatar_url="https://lh3.googleusercontent.com/a/friend",
        ),
    )
    r_login = client.post("/api/auth/google", json={"credential": "google-cred-friend"})
    assert r_login.status_code == 200
    friend_headers = {"Authorization": f"Bearer {r_login.json()['access_token']}"}

    # Bạn bè bấm góc trên phải đổi sang họ tên thật trước khi vào họp
    r_rename = client.patch("/api/auth/me", json={"full_name": "Lê Quang Minh"}, headers=friend_headers)
    assert r_rename.status_code == 200 and r_rename.json()["full_name"] == "Lê Quang Minh"

    # Bấm "Vào phòng" → tự được thêm vào nhóm + nhận đúng URL LiveKit Cloud + vé mang tên thật "Lê Quang Minh"
    r_join = client.post(f"/api/rooms/{room_code}/join", headers=friend_headers)
    assert r_join.status_code == 200
    join_data = r_join.json()
    assert join_data["joined_workspace"] is True
    assert join_data["livekit_url"] == "wss://meetflow-5xz44v1i.livekit.cloud"

    claims = jwt.decode(join_data["token"], "SECRET_CLOUD_0123456789_ABCDEFGHIJKLMN", algorithms=["HS256"])
    assert claims["iss"] == "API_CLOUD_KEY"
    assert claims["name"] == "Lê Quang Minh"
    assert claims["video"]["room"] == room_code


def test_setup_web_and_lan_switch_roundtrip(tmp_path):
    """Chuyển qua lại giữa chế độ Internet (`setup_web`) và LAN (`setup_lan`) không làm mất khóa AI/JWT."""
    import sys
    from pathlib import Path

    scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import setup_lan
    import setup_web

    env_file = tmp_path / ".env"
    env_file.write_text(
        "JWT_SECRET=giu-nguyen-khoa-jwt-0123456789abcdef\n"
        "GEMINI_API_KEY=AQ.giu_nguyen_khoa_gemini\n"
        "CORS_ORIGINS=http://localhost:5173\n"
        "LIVEKIT_URL=http://localhost:7880\n",
        encoding="utf-8",
    )

    # Bật chế độ Web
    setup_lan.update_env(
        env_file,
        {
            "CORS_ORIGINS": f"http://localhost:5173,{setup_web.clean_ngrok_origin('unflawed-nemesis-idly.ngrok-free.dev')}",
            "LIVEKIT_URL": setup_web.clean_livekit_url("https://meetflow-5xz44v1i.livekit.cloud/"),
            "LIVEKIT_API_KEY": "API_CLOUD",
            "LIVEKIT_API_SECRET": "SECRET_CLOUD",
            "GOOGLE_CLIENT_ID": "123.apps.googleusercontent.com",
        },
    )
    web_cfg = setup_lan.read_env(env_file)
    assert web_cfg["JWT_SECRET"] == "giu-nguyen-khoa-jwt-0123456789abcdef"
    assert web_cfg["GEMINI_API_KEY"] == "AQ.giu_nguyen_khoa_gemini"
    assert web_cfg["LIVEKIT_URL"] == "wss://meetflow-5xz44v1i.livekit.cloud"
    assert web_cfg["CORS_ORIGINS"] == "http://localhost:5173,https://unflawed-nemesis-idly.ngrok-free.dev"
    assert web_cfg["GOOGLE_CLIENT_ID"] == "123.apps.googleusercontent.com"

    # Chuyển ngược về LAN hôm đi bảo vệ
    setup_lan.update_env(
        env_file,
        {
            "LIVEKIT_URL": "http://localhost:7880",
            "LIVEKIT_API_KEY": "meetflow",
            "LIVEKIT_API_SECRET": "lan-secret",
        },
    )
    lan_cfg = setup_lan.read_env(env_file)
    assert lan_cfg["LIVEKIT_URL"] == "http://localhost:7880"
    assert lan_cfg["GEMINI_API_KEY"] == "AQ.giu_nguyen_khoa_gemini"
