"""Phần dùng chung cho các bộ chuyển giọng nói → văn bản chạy trên đám mây (ElevenLabs, Gemini...).

Dịch vụ đám mây trả về TỪNG CHỮ kèm mốc thời gian. MeetFlow cần CÂU kèm mốc thời gian (để nghe lại
đồng bộ, ghép bản ghi Online Meeting, lọc tiếng vọng) → ghép chữ thành câu ở đây, mọi bộ dùng chung.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.ai.stt.base import Segment


class CloudSTTError(RuntimeError):
    """Dịch vụ nhận dạng trên đám mây lỗi (mất mạng, sai khóa, hết tiền, quá tải...)."""


# Ghép chữ thành câu: cắt khi gặp dấu kết câu, khi người nói ngừng lâu, hoặc câu quá dài
SENTENCE_END = (".", "?", "!", "…")
PAUSE_SPLIT_SEC = 0.8  # ngừng ≥ 0,8 giây giữa hai chữ → coi như sang câu mới
MAX_SEGMENT_SEC = 15.0  # câu dài quá 15 giây thì cắt ở chỗ ngừng / dấu phẩy gần nhất
HARD_MAX_SEGMENT_SEC = 25.0  # không có chỗ ngắt nào → vẫn cắt cứng để thanh nghe lại không quá dài


def words_to_segments(words: list[tuple[float, float, str]]) -> list[Segment]:
    """[(start, end, chữ), ...] → danh sách câu. Chữ rỗng / thiếu mốc thời gian bị bỏ qua."""
    segments: list[Segment] = []
    cur: list[tuple[float, float, str]] = []

    def flush() -> None:
        if cur:
            text = " ".join(w[2] for w in cur).strip()
            if text:
                segments.append(Segment(start=round(cur[0][0], 2), end=round(cur[-1][1], 2), text=text))
            cur.clear()

    for i, (start, end, text) in enumerate(words):
        text = (text or "").strip()
        if not text:
            continue
        if cur:
            gap = start - cur[-1][1]
            length = end - cur[0][0]
            prev = cur[-1][2]
            if (
                gap >= PAUSE_SPLIT_SEC
                or length > HARD_MAX_SEGMENT_SEC
                or (length > MAX_SEGMENT_SEC and (gap >= 0.3 or prev.endswith(",")))
            ):
                flush()
        cur.append((float(start), float(end), text))
        if text.endswith(SENTENCE_END):
            flush()
    flush()
    return segments


# Từ khóa gợi ý (ElevenLabs): tối đa 50 ký tự, 5 chữ, không chứa < > { } [ ] \
_KEYTERM_BAD = re.compile(r"[<>{}\[\]\\]")
MAX_KEYTERMS = 100  # > 100 từ khóa thì ElevenLabs tính tối thiểu 20 giây mỗi lần gọi


def keyterms_from_hotwords(hotwords: str | None) -> list[str]:
    """Chuỗi tên thành viên "Nguyễn Văn Nam, Nam, anh Nam" → danh sách từ khóa hợp lệ, không trùng."""
    if not hotwords:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in hotwords.split(","):
        term = _KEYTERM_BAD.sub("", raw).strip()
        if not term or len(term) > 50 or len(term.split()) > 5:
            continue
        key = term.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(term)
        if len(out) >= MAX_KEYTERMS:
            break
    return out


def audio_duration_sec(path: str | Path) -> float:
    """Độ dài file âm thanh (giây); 0 nếu không đọc được."""
    try:
        import av

        with av.open(str(path)) as c:
            if c.duration:
                return float(c.duration) / 1_000_000
            stream = c.streams.audio[0]
            if stream.duration and stream.time_base:
                return float(stream.duration * stream.time_base)
    except Exception:  # noqa: BLE001
        return 0.0
    return 0.0


_MIME_BY_SUFFIX = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".webm": "audio/webm",
    ".flac": "audio/flac",
}


def guess_audio_mime(path: str | Path) -> str:
    return _MIME_BY_SUFFIX.get(Path(path).suffix.lower(), "application/octet-stream")


def short_error(text: str, limit: int = 200) -> str:
    """Rút gọn thông báo lỗi trả về từ dịch vụ (không bao giờ chứa khóa API vì khóa nằm ở header)."""
    text = " ".join((text or "").split())
    return text[:limit] + ("…" if len(text) > limit else "")
