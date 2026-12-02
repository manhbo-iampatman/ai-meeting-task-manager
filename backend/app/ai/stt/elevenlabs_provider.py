"""Bộ chuyển giọng nói → văn bản dùng ElevenLabs Scribe (đám mây).

- Gửi NGUYÊN file ghi âm (không qua bước lọc âm của Whisper) tới API `POST /v1/speech-to-text`.
- Xin mốc thời gian từng chữ (`timestamps_granularity=word`) rồi ghép thành câu (`words_to_segments`).
- Tắt nhãn âm thanh kiểu "(cười)", "[sniffing]" (`tag_audio_events=false`) để bản ghi chỉ có lời nói.
- Gửi kèm tên + biệt danh thành viên làm "từ khóa gợi ý" (`keyterms`) → nghe đúng tên người hơn.
  Khác Gemini: ElevenLabs cho dùng từ khóa CÙNG LÚC với mốc thời gian từng chữ.

Đo trên 4 đoạn tự đọc (01/12/2026): scribe_v3 sai 8,4% số từ, Whisper large-v3 trên máy sai 24,9%.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import httpx

from app.ai.stt.base import ProgressCallback, Segment, TranscriptResult
from app.ai.stt.cloud_common import (
    CloudSTTError,
    audio_duration_sec,
    guess_audio_mime,
    keyterms_from_hotwords,
    short_error,
    words_to_segments,
)

log = logging.getLogger(__name__)

API_URL = "https://api.elevenlabs.io/v1/speech-to-text"
# ElevenLabs dùng mã ngôn ngữ ISO-639-3 ("vie"); MeetFlow dùng "vi"
_LANG = {"vi": "vie"}


class ElevenLabsProvider:
    def __init__(self, api_key: str, model_id: str = "scribe_v3", timeout_sec: int = 900, use_keyterms: bool = True):
        self.api_key = api_key
        self.model_id = model_id
        self.timeout_sec = timeout_sec
        self.use_keyterms = use_keyterms
        self.name = f"elevenlabs/{model_id}"

    def _post(self, path: Path, data: dict) -> httpx.Response:
        with path.open("rb") as f:
            return httpx.post(
                API_URL,
                headers={"xi-api-key": self.api_key},
                data=data,
                files={"file": (path.name, f, guess_audio_mime(path))},
                timeout=httpx.Timeout(self.timeout_sec, connect=30),
            )

    def transcribe(
        self,
        audio_path: str | Path,
        language: str | None = "vi",
        on_progress: ProgressCallback | None = None,
        initial_prompt: str | None = None,  # Whisper dùng; ElevenLabs không có khái niệm này
        hotwords: str | None = None,
    ) -> TranscriptResult:
        if not self.api_key:
            raise CloudSTTError("Chưa cấu hình ELEVENLABS_API_KEY trong backend/.env")
        path = Path(audio_path)
        t0 = time.perf_counter()
        if on_progress:
            on_progress(0.05)

        data: dict = {"model_id": self.model_id, "tag_audio_events": "false", "timestamps_granularity": "word"}
        if language:
            data["language_code"] = _LANG.get(language, language)
        keyterms = keyterms_from_hotwords(hotwords) if self.use_keyterms else []
        if keyterms:
            data["keyterms"] = keyterms

        try:
            r = self._post(path, data)
            if r.status_code in (400, 422) and keyterms:
                # Từ khóa không hợp lệ không được làm hỏng cả cuộc họp → thử lại không có từ khóa
                log.warning("ElevenLabs từ chối từ khóa gợi ý (%s) — thử lại không gửi từ khóa", short_error(r.text))
                data.pop("keyterms", None)
                r = self._post(path, data)
        except httpx.HTTPError as e:
            raise CloudSTTError(f"Không kết nối được ElevenLabs: {type(e).__name__}") from e
        if r.status_code != 200:
            raise CloudSTTError(f"ElevenLabs trả lỗi {r.status_code}: {short_error(r.text)}")

        body = r.json()
        words = [
            (float(w["start"]), float(w["end"]), str(w.get("text", "")))
            for w in body.get("words") or []
            if w.get("type", "word") == "word" and w.get("start") is not None and w.get("end") is not None
        ]
        segments = words_to_segments(words)
        if not segments and (body.get("text") or "").strip():
            # Phòng hờ: có chữ nhưng thiếu mốc thời gian → gom thành 1 câu dài bằng cả file
            dur = audio_duration_sec(path)
            segments = [Segment(start=0.0, end=round(dur, 2), text=body["text"].strip())]
        duration = float(body.get("audio_duration_secs") or 0) or audio_duration_sec(path) or (segments[-1].end if segments else 0.0)
        if on_progress:
            on_progress(1.0)
        return TranscriptResult(
            text="\n".join(s.text for s in segments),
            segments=segments,
            language=language or "vi",
            duration_sec=round(duration, 2),
            processing_sec=round(time.perf_counter() - t0, 2),
            model=self.name,
        )
