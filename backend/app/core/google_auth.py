"""Xác thực đăng nhập bằng Google (Google Identity Services — OIDC ID Token).

Luồng hoạt động:
  1. Trình duyệt hiện nút "Tiếp tục với Google" (thư viện chính thức của Google).
  2. Người dùng chọn tài khoản Gmail → Google cấp một `credential` (ID Token dạng JWT có chữ ký RSA của Google).
  3. Trình duyệt gửi `credential` lên `POST /api/auth/google`.
  4. Backend kiểm tra chữ ký RSA, hạn dùng, `aud` (đúng `GOOGLE_CLIENT_ID` của MeetFlow) và `email_verified`.
  5. Hợp lệ → tìm hoặc tạo `User` theo email rồi cấp JWT đăng nhập của MeetFlow như bình thường.
"""

from dataclasses import dataclass

import httpx

from app.core.config import get_settings

# Đánh dấu tài khoản tạo qua Google chưa đặt mật khẩu riêng.
# Không bắt đầu bằng "$2" nên `verify_password()` luôn trả False một cách an toàn.
GOOGLE_ONLY_PASSWORD_HASH = "!google-oauth"

VALID_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}


class GoogleAuthError(Exception):
    """Vé đăng nhập Google không hợp lệ hoặc đã hết hạn."""


@dataclass
class GoogleUser:
    email: str
    full_name: str
    avatar_url: str | None = None


def verify_google_credential(credential: str, client_id: str | None = None) -> GoogleUser:
    """Kiểm tra `credential` (ID Token) do Google cấp và trích thông tin người dùng."""
    cid = (client_id if client_id is not None else get_settings().GOOGLE_CLIENT_ID).strip()
    if not cid:
        raise GoogleAuthError("Chưa cấu hình GOOGLE_CLIENT_ID ở máy chủ")

    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    try:
        payload = id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            audience=cid,
            clock_skew_in_seconds=10,
        )
    except ValueError as e:
        raise GoogleAuthError("Phiên đăng nhập Google không hợp lệ hoặc đã hết hạn") from e
    except Exception as e:  # noqa: BLE001 — mất mạng tới máy chủ lấy khóa công khai của Google
        raise GoogleAuthError("Không kiểm tra được tài khoản Google (kiểm tra kết nối Internet của máy chủ)") from e

    if payload.get("iss") not in VALID_ISSUERS:
        raise GoogleAuthError("Nguồn xác thực Google không hợp lệ")

    email = str(payload.get("email") or "").strip().lower()
    if not email or payload.get("email_verified") is not True:
        raise GoogleAuthError("Tài khoản Google chưa xác minh địa chỉ email")

    raw_name = str(payload.get("name") or payload.get("given_name") or "").strip()
    full_name = (raw_name or email.split("@", 1)[0])[:100]
    picture = str(payload.get("picture") or "").strip()
    avatar_url = picture[:500] if picture else None
    return GoogleUser(email=email, full_name=full_name, avatar_url=avatar_url)


def verify_google_access_token(access_token: str, client_id: str | None = None) -> GoogleUser:
    """Kiểm tra `access_token` từ luồng nút bấm tùy chỉnh (`google.accounts.oauth2.initTokenClient`).

    1. Hỏi `oauth2.googleapis.com/tokeninfo` để xác nhận token này được cấp cho ĐÚNG `GOOGLE_CLIENT_ID`
       của MeetFlow (chống dùng trộm token của ứng dụng khác).
    2. Hỏi `openidconnect.googleapis.com/v1/userinfo` để lấy họ tên, email đã xác minh và ảnh đại diện.
    """
    cid = (client_id if client_id is not None else get_settings().GOOGLE_CLIENT_ID).strip()
    if not cid:
        raise GoogleAuthError("Chưa cấu hình GOOGLE_CLIENT_ID ở máy chủ")

    try:
        # Gửi access_token trong body POST (không đặt trên URL query string) để tránh lọt vào log httpx
        ti_resp = httpx.post(
            "https://oauth2.googleapis.com/tokeninfo",
            data={"access_token": access_token},
            timeout=10.0,
        )
        if ti_resp.status_code != 200:
            raise GoogleAuthError("Phiên đăng nhập Google không hợp lệ hoặc đã hết hạn")
        ti = ti_resp.json()

        if ti.get("aud") != cid and ti.get("azp") != cid:
            raise GoogleAuthError("Token Google không thuộc ứng dụng MeetFlow")

        ui_resp = httpx.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10.0,
        )
        if ui_resp.status_code != 200:
            raise GoogleAuthError("Không lấy được thông tin tài khoản Google")
        ui = ui_resp.json()
    except GoogleAuthError:
        raise
    except httpx.HTTPError as e:
        raise GoogleAuthError("Không kết nối được tới máy chủ xác thực Google") from e

    email = str(ui.get("email") or ti.get("email") or "").strip().lower()
    verified = ui.get("email_verified") is True or str(ti.get("email_verified", "")).lower() == "true"
    if not email or not verified:
        raise GoogleAuthError("Tài khoản Google chưa xác minh địa chỉ email")

    raw_name = str(ui.get("name") or ui.get("given_name") or "").strip()
    full_name = (raw_name or email.split("@", 1)[0])[:100]
    picture = str(ui.get("picture") or "").strip()
    avatar_url = picture[:500] if picture else None
    return GoogleUser(email=email, full_name=full_name, avatar_url=avatar_url)
