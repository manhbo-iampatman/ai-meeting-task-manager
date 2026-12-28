"""Gửi email thông báo F23–F25 qua Gmail SMTP (quyết định 16/11/2026, công tắc tắt email 02/12/2026).

- Chỉ gửi cho người ĐÃ có tài khoản và đang bật "Nhận email thông báo" (hồ sơ cá nhân).
- Chưa cấu hình SMTP (SMTP_USER / SMTP_PASSWORD trống) → chỉ ghi log "bỏ qua", KHÔNG lỗi: chạy thử, chạy test
  không bao giờ gửi email thật.
- Gửi ở hậu trường (BackgroundTasks / luồng riêng) → bấm nút không phải chờ máy chủ email.
- Nội dung có tên việc do AI / người dùng nhập → luôn escape khi đưa vào HTML.
- Không ghi địa chỉ email vào log (dữ liệu cá nhân), chỉ ghi id tài khoản.
"""

from __future__ import annotations

import html
import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr

from app.core.config import get_settings
from app.models import User

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Email:
    user_id: int  # chỉ để ghi log
    to: str
    subject: str
    text: str
    html: str


def smtp_configured() -> bool:
    s = get_settings()
    return bool(s.SMTP_USER and s.SMTP_PASSWORD)


def wants_email(user: User | None) -> bool:
    """Người này có nhận email không (có tài khoản + đang bật công tắc)."""
    return user is not None and bool(user.email) and bool(user.email_notifications)


def send_email(email: Email) -> bool:
    """Gửi 1 email. Trả về True nếu đã gửi. Mọi lỗi đều được nuốt + ghi log (email không được làm hỏng việc chính)."""
    s = get_settings()
    # Tiêu đề chứa tên việc / tên nhóm do người dùng (hoặc AI) nhập. Có dấu xuống dòng thì thư viện email
    # từ chối (chống chèn header) → gộp mọi khoảng trắng thành một dấu cách.
    subject = " ".join(email.subject.split())
    if not smtp_configured():
        log.info("Chưa cấu hình SMTP → bỏ qua email cho tài khoản #%s: %s", email.user_id, subject)
        return False
    try:
        # Tạo email cũng nằm trong `try`: trước 28/12 nằm ngoài nên một email hỏng (tiêu đề / địa chỉ lạ)
        # ném lỗi ra ngoài và các email sau trong cùng lượt `send_all` không được gửi.
        msg = EmailMessage()
        msg["From"] = formataddr((s.EMAIL_FROM_NAME, s.SMTP_USER))
        msg["To"] = email.to
        msg["Subject"] = subject
        msg.set_content(email.text)
        msg.add_alternative(email.html, subtype="html")
        with smtplib.SMTP(s.SMTP_HOST, s.SMTP_PORT, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(s.SMTP_USER, s.SMTP_PASSWORD)
            smtp.send_message(msg)
        log.info("Đã gửi email cho tài khoản #%s: %s", email.user_id, subject)
        return True
    except Exception as e:  # noqa: BLE001 — sai mật khẩu ứng dụng, mất mạng, Gmail từ chối, email hỏng…
        log.warning("Gửi email cho tài khoản #%s thất bại: %s", email.user_id, type(e).__name__)
        return False


def send_all(emails: list[Email]) -> None:
    for e in emails:
        send_email(e)


def app_link(path: str) -> str:
    """Link tuyệt đối tới một trang của MeetFlow (đưa vào email)."""
    return f"{get_settings().app_url.rstrip('/')}{path}"


def render(title: str, intro: str, items: list[str], button_text: str, button_url: str, outro: str = "") -> tuple[str, str]:
    """Tạo nội dung email dạng chữ thường + HTML đơn giản. `items` là các dòng (chữ thường, sẽ được escape)."""
    lines = [intro, ""] + [f"• {i}" for i in items] + ["", f"{button_text}: {button_url}"]
    if outro:
        lines += ["", outro]
    lines += ["", "— MeetFlow · Muốn tắt email: mở MeetFlow → bấm vào tên bạn → bỏ chọn “Nhận email thông báo”."]
    text = "\n".join(lines)

    e = html.escape
    li = "".join(f'<li style="margin:4px 0">{e(i)}</li>' for i in items)
    html_body = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#1e293b;max-width:560px">'
        f'<h2 style="font-size:18px;color:#2563eb;margin:0 0 12px">{e(title)}</h2>'
        f"<p>{e(intro)}</p>"
        f'<ul style="padding-left:20px">{li}</ul>'
        f'<p><a href="{e(button_url, quote=True)}" style="display:inline-block;background:#2563eb;color:#fff;'
        f'padding:8px 16px;border-radius:8px;text-decoration:none">{e(button_text)}</a></p>'
        + (f"<p>{e(outro)}</p>" if outro else "")
        + '<p style="color:#64748b;font-size:12px;margin-top:24px">MeetFlow · Muốn tắt email: mở MeetFlow → bấm vào tên bạn → '
        "bỏ chọn “Nhận email thông báo”.</p></div>"
    )
    return text, html_body
