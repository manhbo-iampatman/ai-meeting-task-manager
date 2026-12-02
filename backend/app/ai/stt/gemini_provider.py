"""Bộ chuyển giọng nói → văn bản dùng Google Gemini Transcribe (đám mây, bản Preview tháng 8/2026).

- Gọi qua API `interactions` (v1beta) — KHÁC cổng `generate_content` mà phần tóm tắt đang dùng.
- Xin mốc thời gian từng chữ (`timestamp_granularities=["word"]`) rồi ghép thành câu.
- KHÔNG gửi được tên thành viên làm từ khóa: Google từ chối nếu vừa xin mốc thời gian vừa gửi
  `custom_vocabulary`. Tên vẫn được ghép đúng tài khoản ở bước hậu xử lý như trước.
- Có mốc thời gian thì mỗi lần gửi tối đa 30 phút → file dài hơn `chunk_sec` được cắt thành nhiều đoạn
  (WAV 16 kHz một kênh), nhận dạng lần lượt rồi dời mốc thời gian từng đoạn về đúng vị trí.

Đo trên 4 đoạn tự đọc (01/12/2026, chưa bật mốc thời gian): sai 8,6% số từ.
"""

from __future__ import annotations

import logging
import tempfile
import time
import wave
from pathlib import Path

from app.ai.stt.base import ProgressCallback, Segment, TranscriptResult
from app.ai.stt.cloud_common import (
    CloudSTTError,
    audio_duration_sec,
    guess_audio_mime,
    short_error,
    words_to_segments,
)

log = logging.getLogger(__name__)

_LANG = {"vi": "vi-VN"}
_SR = 16000


def split_audio_wav(path: Path, chunk_sec: float, out_dir: Path) -> list[tuple[Path, float]]:
    """Cắt file thành các đoạn WAV 16 kHz một kênh dài `chunk_sec` giây → [(file đoạn, giây bắt đầu)]."""
    import av

    per_chunk = int(chunk_sec * _SR)
    chunks: list[tuple[Path, float]] = []
    writer: wave.Wave_write | None = None
    written = 0

    def new_writer() -> wave.Wave_write:
        p = out_dir / f"chunk_{len(chunks):03d}.wav"
        chunks.append((p, len(chunks) * chunk_sec))
        w = wave.open(str(p), "wb")
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(_SR)
        return w

    def write(pcm: bytes) -> None:
        nonlocal writer, written
        while pcm:
            if writer is None or written >= per_chunk:
                if writer is not None:
                    writer.close()
                writer, written = new_writer(), 0
            room = (per_chunk - written) * 2
            part, pcm = pcm[:room], pcm[room:]
            writer.writeframes(part)
            written += len(part) // 2

    resampler = av.AudioResampler(format="s16", layout="mono", rate=_SR)
    with av.open(str(path)) as c:
        for frame in c.decode(audio=0):
            for out in resampler.resample(frame):
                write(bytes(out.planes[0])[: out.samples * 2])
    for out in resampler.resample(None):
        write(bytes(out.planes[0])[: out.samples * 2])
    if writer is not None:
        writer.close()
    return chunks


def _seconds(v) -> float | None:
    """"1.250s" / 1.25 / {"seconds":1,"nanos":250000000} → 1.25."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.strip().rstrip("s"))
        except ValueError:
            return None
    secs = getattr(v, "seconds", None) if not isinstance(v, dict) else v.get("seconds")
    nanos = getattr(v, "nanos", None) if not isinstance(v, dict) else v.get("nanos")
    if secs is None and nanos is None:
        return None
    return float(secs or 0) + float(nanos or 0) / 1e9


def _get(obj, key):
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def extract_words(response) -> list[tuple[float, float, str]]:
    """Lấy các chữ có mốc thời gian (annotation `word_info`) trong kết quả của `interactions.create`."""
    words: list[tuple[float, float, str]] = []
    for step in _get(response, "steps") or []:
        for content in _get(step, "content") or []:
            for ann in _get(content, "annotations") or []:
                if _get(ann, "type") != "word_info":
                    continue
                start, end = _seconds(_get(ann, "start_offset")), _seconds(_get(ann, "end_offset"))
                text = _get(ann, "text") or ""
                if start is not None and end is not None and text.strip():
                    words.append((start, end, text))
    return words


class GeminiTranscribeProvider:
    def __init__(self, api_key: str, model: str = "gemini-3.5-transcribe", chunk_sec: int = 1200, timeout_sec: int = 900):
        self.api_key = api_key
        self.model_name = model
        self.chunk_sec = chunk_sec
        self.timeout_sec = timeout_sec
        self.name = model
        self._client = None

    @property
    def client(self):
        if self._client is None:
            from google import genai

            self._client = genai.Client(
                api_key=self.api_key,
                http_options={"api_version": "v1beta", "timeout": self.timeout_sec * 1000},
            )
        return self._client

    def _chunks(self, path: Path, tmp: Path) -> list[tuple[Path, float]]:
        dur = audio_duration_sec(path)
        # Chỉ cắt khi dài hơn hẳn 1 đoạn (tránh đoạn cuối chỉ vài giây)
        if dur and dur > self.chunk_sec + 60:
            return split_audio_wav(path, self.chunk_sec, tmp)
        return [(path, 0.0)]

    def _transcribe_one(self, path: Path, language: str | None):
        mime = guess_audio_mime(path)
        up = self.client.files.upload(file=str(path), config={"mime_type": mime})
        try:
            cfg: dict = {"transcription_config": {"mode": {"type": "verbatim", "timestamp_granularities": ["word"]}}}
            if language:
                cfg["transcription_config"]["language_codes"] = [_LANG.get(language, language)]
            return self.client.interactions.create(
                model=self.model_name,
                input=[{"type": "audio", "uri": up.uri, "mime_type": up.mime_type or mime}],
                generation_config=cfg,
            )
        finally:
            try:
                self.client.files.delete(name=up.name)  # không để ghi âm nằm lại trên máy chủ Google
            except Exception:  # noqa: BLE001
                log.warning("Không xóa được file tạm trên Google (%s)", up.name)

    def transcribe(
        self,
        audio_path: str | Path,
        language: str | None = "vi",
        on_progress: ProgressCallback | None = None,
        initial_prompt: str | None = None,  # Gemini không nhận gợi ý khi đã xin mốc thời gian từng chữ
        hotwords: str | None = None,
    ) -> TranscriptResult:
        if not self.api_key:
            raise CloudSTTError("Chưa cấu hình GEMINI_API_KEY trong backend/.env")
        path = Path(audio_path)
        t0 = time.perf_counter()
        if on_progress:
            on_progress(0.05)
        segments: list[Segment] = []
        with tempfile.TemporaryDirectory(prefix="meetflow_stt_") as tmp:
            chunks = self._chunks(path, Path(tmp))
            for i, (chunk, offset) in enumerate(chunks):
                try:
                    resp = self._transcribe_one(chunk, language)
                except CloudSTTError:
                    raise
                except Exception as e:  # noqa: BLE001
                    raise CloudSTTError(f"Gemini Transcribe lỗi: {type(e).__name__}: {short_error(str(e))}") from e
                words = [(s + offset, e + offset, t) for s, e, t in extract_words(resp)]
                part = words_to_segments(words)
                if not part and (getattr(resp, "output_text", None) or "").strip():
                    end = offset + (audio_duration_sec(chunk) or 0.0)
                    part = [Segment(start=round(offset, 2), end=round(end, 2), text=resp.output_text.strip())]
                segments.extend(part)
                if on_progress:
                    on_progress(0.05 + 0.95 * (i + 1) / len(chunks))
        duration = audio_duration_sec(path) or (segments[-1].end if segments else 0.0)
        return TranscriptResult(
            text="\n".join(s.text for s in segments),
            segments=segments,
            language=language or "vi",
            duration_sec=round(duration, 2),
            processing_sec=round(time.perf_counter() - t0, 2),
            model=self.name,
        )
