"""Bộ nhận dạng giọng nói trên đám mây (ElevenLabs, Gemini) + dự phòng Whisper.

Không gọi dịch vụ thật: thay `httpx.post` / client Google bằng bản giả → chạy nhanh, không tốn tiền.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ai import stt as stt_module
from app.ai.stt import elevenlabs_provider as el_mod
from app.ai.stt.base import Segment, TranscriptResult
from app.ai.stt.cloud_common import CloudSTTError, keyterms_from_hotwords, words_to_segments
from app.ai.stt.elevenlabs_provider import ElevenLabsProvider
from app.ai.stt.fallback import FallbackSTTProvider
from app.ai.stt.gemini_provider import GeminiTranscribeProvider, extract_words


@pytest.fixture
def audio(tmp_path: Path) -> Path:
    p = tmp_path / "hop.m4a"
    p.write_bytes(b"fake-audio")
    return p


# ---------- Ghép chữ thành câu ----------


def test_words_to_segments_splits_on_sentence_end_and_pause():
    words = [
        (0.0, 0.3, "Chào"), (0.35, 0.6, "cả"), (0.65, 1.0, "nhóm."),  # dấu chấm → hết câu
        (1.2, 1.5, "Lan"), (1.55, 1.9, "ơi"),
        (3.0, 3.4, "Dạ"), (3.45, 3.8, "em"), (3.85, 4.2, "đây"),  # ngừng 1,1 giây → câu mới
    ]
    segs = words_to_segments(words)
    assert [s.text for s in segs] == ["Chào cả nhóm.", "Lan ơi", "Dạ em đây"]
    assert (segs[0].start, segs[0].end) == (0.0, 1.0)
    assert (segs[2].start, segs[2].end) == (3.0, 4.2)


def test_words_to_segments_caps_very_long_runs():
    # 40 giây nói liền không dấu, không ngừng → không để 1 câu dài 40 giây
    words = [(i * 0.5, i * 0.5 + 0.45, f"từ{i}") for i in range(80)]
    segs = words_to_segments(words)
    assert len(segs) >= 2
    assert all(s.end - s.start <= 25.5 for s in segs)
    assert " ".join(s.text for s in segs).split() == [w[2] for w in words]  # không mất chữ nào


def test_keyterms_from_hotwords_filters_invalid_and_duplicates():
    hot = "Nguyễn Văn Nam, Nam, nam, anh Nam, [Lan], " + "rất dài " * 10 + ", một hai ba bốn năm sáu"
    terms = keyterms_from_hotwords(hot)
    assert terms == ["Nguyễn Văn Nam", "Nam", "anh Nam", "Lan"]
    assert keyterms_from_hotwords(None) == []


# ---------- ElevenLabs ----------


class _Resp:
    def __init__(self, status: int, body: dict | None = None, text: str = ""):
        self.status_code = status
        self._body = body or {}
        self.text = text or json.dumps(self._body)

    def json(self):
        return self._body


EL_BODY = {
    "language_code": "vie",
    "text": "Chào cả nhóm. Lan làm slide nhé.",
    "audio_duration_secs": 4.2,
    "words": [
        {"text": "Chào", "start": 0.1, "end": 0.3, "type": "word"},
        {"text": " ", "start": 0.3, "end": 0.35, "type": "spacing"},
        {"text": "cả", "start": 0.35, "end": 0.5, "type": "word"},
        {"text": "nhóm.", "start": 0.55, "end": 0.9, "type": "word"},
        {"text": "Lan", "start": 2.0, "end": 2.2, "type": "word"},
        {"text": "làm", "start": 2.25, "end": 2.4, "type": "word"},
        {"text": "slide", "start": 2.45, "end": 2.8, "type": "word"},
        {"text": "nhé.", "start": 2.85, "end": 3.1, "type": "word"},
    ],
}


def test_elevenlabs_builds_segments_and_sends_keyterms(monkeypatch, audio):
    calls = []

    def fake_post(url, headers, data, files, timeout):
        calls.append({"url": url, "headers": headers, "data": dict(data), "file": files["file"][0]})
        return _Resp(200, EL_BODY)

    monkeypatch.setattr(el_mod.httpx, "post", fake_post)
    p = ElevenLabsProvider(api_key="k", model_id="scribe_v3")
    progress = []
    r = p.transcribe(audio, language="vi", on_progress=progress.append, initial_prompt="bỏ qua", hotwords="Trần Thị Lan, Lan")

    assert [s.text for s in r.segments] == ["Chào cả nhóm.", "Lan làm slide nhé."]
    assert r.model == "elevenlabs/scribe_v3" and r.duration_sec == 4.2
    sent = calls[0]["data"]
    assert sent["model_id"] == "scribe_v3"
    assert sent["language_code"] == "vie"
    assert sent["timestamps_granularity"] == "word"
    assert sent["tag_audio_events"] == "false"
    assert sent["keyterms"] == ["Trần Thị Lan", "Lan"]
    assert calls[0]["headers"] == {"xi-api-key": "k"}
    assert progress[-1] == 1.0


def test_elevenlabs_retries_without_keyterms_when_rejected(monkeypatch, audio):
    sent = []

    def fake_post(url, headers, data, files, timeout):
        sent.append(dict(data))
        return _Resp(422, text='{"detail":"invalid keyterm"}') if "keyterms" in data else _Resp(200, EL_BODY)

    monkeypatch.setattr(el_mod.httpx, "post", fake_post)
    r = ElevenLabsProvider(api_key="k").transcribe(audio, hotwords="Nam")
    assert len(sent) == 2 and "keyterms" in sent[0] and "keyterms" not in sent[1]
    assert r.segments


def test_elevenlabs_error_and_missing_key(monkeypatch, audio):
    monkeypatch.setattr(el_mod.httpx, "post", lambda *a, **k: _Resp(401, text='{"detail":"invalid api key"}'))
    with pytest.raises(CloudSTTError, match="401"):
        ElevenLabsProvider(api_key="sai").transcribe(audio)
    with pytest.raises(CloudSTTError, match="ELEVENLABS_API_KEY"):
        ElevenLabsProvider(api_key="").transcribe(audio)


# ---------- Gemini ----------


def _gemini_response(words: list[tuple[str, str, str]], text: str = "x"):
    return SimpleNamespace(
        output_text=text,
        steps=[SimpleNamespace(content=[SimpleNamespace(annotations=[
            SimpleNamespace(type="word_info", text=t, start_offset=s, end_offset=e) for t, s, e in words
        ])])],
    )


def test_extract_words_parses_offsets():
    resp = _gemini_response([("Xin", "0.100s", "0.400s"), ("chào.", "0.500s", "0.900s")])
    assert extract_words(resp) == [(0.1, 0.4, "Xin"), (0.5, 0.9, "chào.")]


def test_gemini_chunks_are_shifted_and_files_deleted(monkeypatch, audio):
    deleted, created = [], []
    responses = iter([
        _gemini_response([("Phần", "0.5s", "0.8s"), ("một.", "0.9s", "1.2s")]),
        _gemini_response([("Phần", "0.5s", "0.8s"), ("hai.", "0.9s", "1.2s")]),
    ])

    class FakeClient:
        files = SimpleNamespace(
            upload=lambda file, config: SimpleNamespace(uri=f"uri:{file}", mime_type=config["mime_type"], name=f"files/{len(created)}"),
            delete=lambda name: deleted.append(name),
        )
        interactions = SimpleNamespace(create=lambda **kw: (created.append(kw), next(responses))[1])

    p = GeminiTranscribeProvider(api_key="k", chunk_sec=1200)
    p._client = FakeClient()
    monkeypatch.setattr(p, "_chunks", lambda path, tmp: [(path, 0.0), (path, 1200.0)])  # giả lập file dài 2 đoạn
    r = p.transcribe(audio, language="vi")

    assert [(s.start, s.text) for s in r.segments] == [(0.5, "Phần một."), (1200.5, "Phần hai.")]
    assert len(deleted) == 2  # không để ghi âm nằm lại trên máy chủ Google
    cfg = created[0]["generation_config"]["transcription_config"]
    assert cfg["mode"]["timestamp_granularities"] == ["word"]
    assert cfg["language_codes"] == ["vi-VN"]
    assert "custom_vocabulary" not in cfg  # Google từ chối nếu dùng chung với mốc thời gian


# ---------- Dự phòng Whisper ----------


class _Ok:
    name = "faster-whisper/large-v3"

    def __init__(self):
        self.calls = 0
        self.model = SimpleNamespace(model="ct2")

    def transcribe(self, audio_path, language="vi", on_progress=None, initial_prompt=None, hotwords=None):
        self.calls += 1
        return TranscriptResult(text="a", segments=[Segment(0, 1, "a")], model=self.name)


class _Broken:
    name = "elevenlabs/scribe_v3"

    def transcribe(self, *a, **k):
        raise CloudSTTError("ElevenLabs trả lỗi 503: quá tải")


def test_fallback_uses_whisper_when_cloud_fails_and_labels_model():
    made = []

    def make():
        made.append(_Ok())
        return made[-1]

    p = FallbackSTTProvider(_Broken(), make)
    assert p.model is None and not made  # chưa lỗi thì chưa nạp Whisper (không tốn VRAM)
    r = p.transcribe("x.wav", hotwords="Nam")
    assert r.model == "faster-whisper/large-v3 (dự phòng: elevenlabs/scribe_v3 lỗi)"
    assert "503" in p.last_error
    assert p.model is made[0].model  # để unload_stt_provider() nhả được VRAM của Whisper dự phòng
    p.transcribe("y.wav")
    assert len(made) == 1 and made[0].calls == 2  # Whisper chỉ nạp 1 lần


def test_fallback_disabled_reraises():
    with pytest.raises(CloudSTTError):
        FallbackSTTProvider(_Broken(), None).transcribe("x.wav")


def test_fallback_passes_through_success():
    ok = _Ok()
    ok.name = "elevenlabs/scribe_v3"
    p = FallbackSTTProvider(ok, lambda: pytest.fail("không được nạp Whisper khi đám mây chạy tốt"))
    r = p.transcribe("x.wav")
    assert r.model == "elevenlabs/scribe_v3" and p.last_error is None


def test_get_stt_provider_selects_cloud_with_fallback(monkeypatch):
    from app.core.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "STT_PROVIDER", "elevenlabs")
    monkeypatch.setattr(s, "ELEVENLABS_API_KEY", "k")
    monkeypatch.setattr(stt_module, "_provider", None)
    p = stt_module.get_stt_provider()
    try:
        assert isinstance(p, FallbackSTTProvider)
        assert p.primary.name == f"elevenlabs/{s.ELEVENLABS_STT_MODEL}"
        assert p._fallback is None  # Whisper chưa được nạp
        stt_module.unload_stt_provider()  # không lỗi dù chưa có Whisper
    finally:
        monkeypatch.setattr(stt_module, "_provider", None)
