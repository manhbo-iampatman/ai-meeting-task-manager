"""Bộ nhận dạng có dự phòng: dùng dịch vụ đám mây trước, lỗi thì tự chạy Whisper trên máy.

Whisper chỉ được nạp vào GPU khi THẬT SỰ phải dùng dự phòng (lần đầu bộ đám mây lỗi) → bình thường
không chiếm VRAM. Bản ghi nào phải dùng dự phòng thì tên mô hình ghi rõ, ví dụ
"faster-whisper/large-v3 (dự phòng: elevenlabs/scribe_v3 lỗi)" → trang cuộc họp hiện cho người dùng biết.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from app.ai.stt.base import ProgressCallback, TranscriptResult

log = logging.getLogger(__name__)

FALLBACK_MARK = "(dự phòng:"


def merge_model_labels(*labels: str | None) -> str | None:
    """Gộp tên mô hình của NHIỀU lần nhận dạng thành một nhãn cho cả bản ghi.

    Online Meeting nhận dạng từng người một: chỉ cần MỘT người phải dùng Whisper dự phòng là cả bản ghi
    mang nhãn dự phòng, để trang cuộc họp cảnh báo. (Trước 02/12 nhãn lấy theo người CUỐI CÙNG → người
    trước bị dự phòng mà không ai biết, hoặc ngược lại.)
    """
    real = [label for label in labels if label]
    for label in real:
        if FALLBACK_MARK in label:
            return label
    return real[0] if real else None


class FallbackSTTProvider:
    def __init__(self, primary, make_fallback: Callable[[], object] | None):
        self.primary = primary
        self._make_fallback = make_fallback
        self._fallback = None
        self._last = primary
        self.name = primary.name
        self.last_error: str | None = None  # lỗi của bộ đám mây ở lần gọi gần nhất (None = không lỗi)

    @property
    def fallback(self):
        if self._fallback is None and self._make_fallback is not None:
            self._fallback = self._make_fallback()
        return self._fallback

    # `unload_stt_provider()` / `get_stt_provider()` dò `.model.model` để nhả / nạp lại Whisper trên GPU
    @property
    def model(self):
        return getattr(self._fallback, "model", None) if self._fallback is not None else None

    # Thông tin chẩn đoán của lần chạy gần nhất (jobs.py ghi log)
    @property
    def dropped(self):
        return getattr(self._last, "dropped", None)

    @property
    def prompt_echo(self):
        return getattr(self._last, "prompt_echo", False)

    def transcribe(
        self,
        audio_path: str | Path,
        language: str | None = "vi",
        on_progress: ProgressCallback | None = None,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
    ) -> TranscriptResult:
        try:
            result = self.primary.transcribe(
                audio_path, language=language, on_progress=on_progress, initial_prompt=initial_prompt, hotwords=hotwords
            )
            self._last, self.last_error = self.primary, None
            return result
        except Exception as e:
            if self._make_fallback is None:
                raise
            self.last_error = f"{type(e).__name__}: {str(e)[:200]}"
            log.warning("%s lỗi (%s) → chuyển sang Whisper trên máy", self.primary.name, self.last_error)
        fb = self.fallback
        self._last = fb
        result = fb.transcribe(
            audio_path, language=language, on_progress=on_progress, initial_prompt=initial_prompt, hotwords=hotwords
        )
        result.model = f"{result.model} {FALLBACK_MARK} {self.primary.name} lỗi)"[:100]
        return result
