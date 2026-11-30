"""Mở file âm thanh an toàn bằng PyAV (chống khai thác FFmpeg `ffconcat` / playlist / protocol).

Phòng vệ nhiều lớp cho lỗ hổng S1:
1. Từ chối cú pháp URL / giao thức FFmpeg (`http://`, `concat:`, `pipe:`, `subfile:`, `|`, ký tự điều khiển).
2. Từ chối ngay chữ ký playlist/manifest (`ffconcat`, `#EXTM3U`, `#EXT-X-`, `<MPD`, `[playlist]`,
   `;FFMETADATA`, `<asx`, `<smil`, SDP `v=0`), kể cả khi bị bọc sau tiêu đề ID3v2 hoặc BOM/comment.
3. Nhận diện container âm thanh thật từ magic bytes theo allowlist nghiêm ngặt
   (`matroska`, `wav`, `ogg`, `flac`, `mp3`, `mov`, `aac`, `amr`, `asf`) — KHÔNG BAO GIỜ cho phép
   `concat`, `hls`, `dash`, `sdp`, `rtp`, `rtsp`, `http`, `pipe`, `image2`, `tty`.
4. Truyền tường minh `format=fmt` và `options={"protocol_whitelist": "file"}` vào `av.open(...)`,
   rồi kiểm tra lại `container.format.name` với allowlist trước khi trả về.
"""

from __future__ import annotations

from pathlib import Path
import re

_HEAD_READ_BYTES = 4096
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")

ALLOWED_INPUT_FORMATS: frozenset[str] = frozenset(
    {"matroska", "wav", "ogg", "flac", "mp3", "mov", "aac", "amr", "asf"}
)

ALLOWED_CONTAINER_TOKENS: frozenset[str] = frozenset(
    {
        "matroska",
        "webm",
        "wav",
        "ogg",
        "flac",
        "mp3",
        "mov",
        "mp4",
        "m4a",
        "3gp",
        "3g2",
        "mj2",
        "aac",
        "amr",
        "asf",
    }
)

DISALLOWED_FORMAT_TOKENS: frozenset[str] = frozenset(
    {
        "concat",
        "hls",
        "dash",
        "sdp",
        "rtp",
        "rtsp",
        "http",
        "https",
        "pipe",
        "image2",
        "image2pipe",
        "tty",
        "ffmetadata",
        "webm_dash_manifest",
        "lavfi",
    }
)

_ASF_GUID = b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c"

_PLAYLIST_LINE_PREFIXES = (
    b"ffconcat",
    b"#extm3u",
    b"#ext-x-",
    b"<mpd",
    b"[playlist]",
    b";ffmetadata",
    b"<asx",
    b"<smil",
)


class UnsafeAudioError(ValueError):
    """File âm thanh có chữ ký playlist/manifest hoặc container không nằm trong allowlist an toàn."""


def validate_safe_path_syntax(path: str | Path) -> Path:
    """Chặn đường dẫn chứa giao thức FFmpeg (`http://`, `concat:a|b`, `file:...`, `pipe:0`, NUL/CR/LF)."""
    raw = str(path)
    if not raw or "\x00" in raw or "\n" in raw or "\r" in raw:
        raise UnsafeAudioError("Đường dẫn file âm thanh không hợp lệ")
    if "://" in raw:
        raise UnsafeAudioError("Không cho phép mở âm thanh từ URL hoặc giao thức mạng")
    rest = raw[2:] if _WINDOWS_DRIVE_RE.match(raw) else raw
    if ":" in rest or "|" in rest:
        raise UnsafeAudioError("Không cho phép cú pháp giao thức FFmpeg trong đường dẫn âm thanh")
    return Path(raw)


def _strip_bom(data: bytes) -> bytes:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16", errors="ignore").encode("utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            return data[2:]
    return data


def is_playlist_payload(data: bytes) -> bool:
    """Kiểm tra nhanh một đoạn đầu file có chứa chữ ký playlist/manifest nguy hiểm không."""
    if not data:
        return False
    head = _strip_bom(data[:_HEAD_READ_BYTES])
    stripped = head.lstrip(b" \t\r\n\f\v")
    low = stripped.lower()
    if not low:
        return False

    if low.startswith(_PLAYLIST_LINE_PREFIXES):
        return True
    if low.startswith((b"v=0\n", b"v=0\r\n")):
        return True
    if low.startswith(b"<?xml") and any(tag in low for tag in (b"<mpd", b"<asx", b"<smil")):
        return True
    if b"ffconcat version" in low:
        return True

    # Kiểm tra từng dòng đầu (bắt cả trường hợp `# comment\nffconcat version 1.0` hoặc `#EXTM3U` sau dòng chú thích)
    for raw_line in low.splitlines()[:64]:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(_PLAYLIST_LINE_PREFIXES):
            return True
    return False


def _id3v2_end_offset(header: bytes) -> int | None:
    """Tính vị trí kết thúc khối tiêu đề ID3v2 (nếu `header` bắt đầu bằng `ID3`)."""
    if len(header) < 10 or not header.startswith(b"ID3"):
        return None
    b6, b7, b8, b9 = header[6], header[7], header[8], header[9]
    if (b6 | b7 | b8 | b9) >= 0x80:
        return None
    tag_size = (b6 << 21) | (b7 << 14) | (b8 << 7) | b9
    footer = 10 if (header[5] & 0x10) else 0
    return 10 + tag_size + footer


def is_playlist_file(path: str | Path) -> bool:
    """Kiểm tra file trên đĩa có phải playlist/manifest không (kể cả khi bị bọc sau tiêu đề ID3v2)."""
    p = validate_safe_path_syntax(path)
    with p.open("rb") as f:
        head = f.read(_HEAD_READ_BYTES)
        if is_playlist_payload(head):
            return True
        # Chống polyglot `ID3v2 + ffconcat` (FFmpeg tự nhảy qua khối ID3v2 trước khi dò định dạng)
        offset = 0
        cur = head
        for _ in range(4):
            rel_end = _id3v2_end_offset(cur)
            if rel_end is None:
                break
            offset += rel_end
            f.seek(offset)
            cur = f.read(_HEAD_READ_BYTES)
            if not cur:
                break
            if is_playlist_payload(cur):
                return True
    return False


def detect_audio_format_from_bytes(header: bytes) -> str:
    """Suy ra tên demuxer PyAV/FFmpeg hợp lệ từ magic bytes đầu file; từ chối mọi định dạng lạ."""
    if not header:
        raise UnsafeAudioError("File âm thanh rỗng")
    if is_playlist_payload(header):
        raise UnsafeAudioError("Từ chối file danh sách phát/manifest không hợp lệ")

    # Matroska / WebM (EBML)
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return "matroska"
    # WAV (RIFF....WAVE)
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE":
        return "wav"
    # Ogg / Opus / Vorbis
    if header.startswith(b"OggS"):
        return "ogg"
    # FLAC
    if header.startswith(b"fLaC"):
        return "flac"
    # MP4 / M4A / MOV (ISO BMFF `....ftyp`)
    if len(header) >= 8 and header[4:8] == b"ftyp":
        return "mov"
    # MP3 with ID3v2 header
    if header.startswith(b"ID3"):
        return "mp3"
    # ADTS AAC (`0xFFF`, layer bits == 00)
    if len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xF6) == 0xF0:
        return "aac"
    # Raw MPEG Audio frame sync (MP3/MP2/MP1: 11-bit sync, valid version != 01, layer != 00, valid bitrate/rate)
    if (
        len(header) >= 3
        and header[0] == 0xFF
        and (header[1] & 0xE0) == 0xE0
        and (header[1] & 0x18) != 0x08
        and (header[1] & 0x06) != 0x00
        and (header[2] & 0xF0) != 0xF0
        and (header[2] & 0x0C) != 0x0C
    ):
        return "mp3"
    # AMR / AMR-WB
    if header.startswith((b"#!AMR\n", b"#!AMR-WB\n")):
        return "amr"
    # WMA / ASF
    if header.startswith(_ASF_GUID):
        return "asf"

    raise UnsafeAudioError("Định dạng container âm thanh không được hỗ trợ hoặc không hợp lệ")


def detect_audio_format(path: str | Path) -> str:
    """Đọc magic bytes từ đĩa, từ chối playlist/polyglot và trả về tên demuxer nằm trong allowlist."""
    p = validate_safe_path_syntax(path)
    if is_playlist_file(p):
        raise UnsafeAudioError("Từ chối file danh sách phát/manifest không hợp lệ")
    with p.open("rb") as f:
        header = f.read(_HEAD_READ_BYTES)
    fmt = detect_audio_format_from_bytes(header)
    if fmt not in ALLOWED_INPUT_FORMATS:
        raise UnsafeAudioError(f"Định dạng âm thanh không nằm trong danh sách cho phép: {fmt}")
    return fmt


def _validate_container_format(container) -> None:
    """Kiểm tra lại `container.format.name` sau `av.open(...)` để chắc chắn không phải `concat`/playlist."""
    fmt_obj = getattr(container, "format", None)
    if fmt_obj is None and hasattr(container, "inner"):
        fmt_obj = getattr(container.inner, "format", None)
    fmt_name = (getattr(fmt_obj, "name", None) or "").strip().lower()
    tokens = {tok.strip() for tok in fmt_name.split(",") if tok.strip()}
    if not tokens or (tokens & DISALLOWED_FORMAT_TOKENS) or not tokens.issubset(ALLOWED_CONTAINER_TOKENS):
        raise UnsafeAudioError(f"Container giải mã không nằm trong danh sách cho phép: {fmt_name or '<empty>'}")


def safe_open_audio(
    path: str | Path,
    *,
    allowed_formats: frozenset[str] | None = None,
):
    """Mở file âm thanh ở chế độ chỉ đọc qua PyAV với kiểm tra magic bytes + allowlist + `protocol_whitelist=file`.

    Ném `UnsafeAudioError` (lớp con của `ValueError`) TRƯỚC khi gọi `av.open` nếu file là playlist
    hoặc không có magic bytes của container âm thanh hợp lệ.
    """
    p = validate_safe_path_syntax(path)
    fmt = detect_audio_format(p)
    if allowed_formats is not None and fmt not in allowed_formats:
        raise UnsafeAudioError(f"Định dạng âm thanh {fmt!r} không phù hợp ngữ cảnh xử lý")

    import av

    container = av.open(str(p), mode="r", format=fmt, options={"protocol_whitelist": "file"})
    try:
        _validate_container_format(container)
    except Exception:
        try:
            container.close()
        except Exception:  # noqa: BLE001
            pass
        raise
    return container
