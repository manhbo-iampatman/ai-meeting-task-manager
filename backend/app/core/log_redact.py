"""Che token / vé / Bearer header trong log của uvicorn, httpx và httpcore (lớp phòng hờ).

uvicorn và httpx ghi đường link của mỗi request vào log, kể cả phần sau dấu "?". Nếu link có
`access_token=...`, `id_token=...`, `refresh_token=...`, `token=...`, `ticket=...` hoặc log
chứa `Bearer <token>` thì ai đọc được log sẽ lấy được bí mật. Bộ lọc này thay giá trị đó
bằng *** trước khi dòng log được in ra.
"""

import logging
import re

# Dùng negative lookbehind thay cho \b để bắt chính xác các tham số có dấu gạch dưới như access_token=
_SECRET_IN_URL = re.compile(
    r"(?<![A-Za-z0-9_])(access_token|id_token|refresh_token|token|ticket)=([^&\s\"'<>),;]+)",
    re.IGNORECASE,
)
_BEARER_TOKEN = re.compile(
    r"\b(Bearer)[ \t]+([^\s\"'<>),;\]\}]+)",
    re.IGNORECASE,
)

_TARGET_LOGGERS = (
    "uvicorn.access",
    "uvicorn.error",
    "httpx",
    "httpcore",
    "httpcore.connection",
    "httpcore.http11",
    "httpcore.http2",
    "httpcore.proxy",
    "httpcore.socks",
)


def redact(text: str) -> str:
    text = _SECRET_IN_URL.sub(r"\1=***", text)
    return _BEARER_TOKEN.sub(r"\1 ***", text)


def _redact_value(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, dict):
        return {k: _redact_value(v) for k, v in value.items()}
    return value


def _redact_msg(msg: str, has_args: bool) -> str:
    if not has_args:
        return redact(msg)
    # Giữ nguyên placeholder định dạng kiểu "ticket=%s" hoặc "Bearer %s" để tránh vỡ phép nội suy `%`
    msg = _SECRET_IN_URL.sub(lambda m: m.group(0) if "%" in m.group(0) else f"{m.group(1)}=***", msg)
    return _BEARER_TOKEN.sub(lambda m: m.group(0) if "%" in m.group(0) else f"{m.group(1)} ***", msg)


class RedactSecretsFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        has_args = bool(record.args)
        if isinstance(record.msg, str):
            record.msg = _redact_msg(record.msg, has_args)
        if has_args:
            record.args = _redact_value(record.args)
        # Dự phòng khi bí mật chỉ hình thành sau khi ghép msg + args (vd: "ticket=%s", "secret" hoặc httpx.URL)
        try:
            rendered = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        clean = redact(rendered)
        if clean != rendered:
            record.msg, record.args = clean, ()
        return True  # không bỏ dòng log nào, chỉ che bớt


def install() -> None:
    """Gắn bộ lọc vào các logger của uvicorn, httpx, httpcore và các handler của root logger."""
    f = RedactSecretsFilter()
    for name in _TARGET_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(x, RedactSecretsFilter) for x in logger.filters):
            logger.addFilter(f)
    for handler in logging.getLogger().handlers:
        if not any(isinstance(x, RedactSecretsFilter) for x in handler.filters):
            handler.addFilter(f)
