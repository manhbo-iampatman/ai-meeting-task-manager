"""Kiểm thử cố định cho các nâng cấp STT (gọt lặp từ, lọc hotwords, nhả VRAM),
tiền xử lý âm thanh trong RAM, LiveKit keep-alive và endpoint sửa chính tả AI."""

from __future__ import annotations

import hashlib
from pathlib import Path
import wave

import httpx
import numpy as np

from app.ai.audio_preprocess import preprocess_audio_for_stt
import app.ai.stt as stt_pkg
from app.ai.stt import unload_stt_provider
from app.ai.stt.faster_whisper_provider import collapse_consecutive_repeats, is_prompt_echo
from app.ai.llm.base import LLMError
from app.core.livekit import LiveKitAPI
from app.models import Meeting, MeetingStatus, Transcript
from app.services import transcript_polish
from app.services.transcript_polish import POLISH_MODEL, polish_transcript_segments
from app.workers.jobs import filter_vietnamese_hotwords, is_valid_vietnamese_name
from tests.conftest import auth, register


def test_collapse_consecutive_repeats_preserves_vietnamese_reduplication():
    assert collapse_consecutive_repeats("sử dụng, sử dụng, sử dụng, sử dụng") == "sử dụng"
    assert collapse_consecutive_repeats("cái này cái này cái này ổn.") == "cái này ổn."
    assert collapse_consecutive_repeats("đi họp, đi họp, đi họp nhé") == "đi họp nhé"
    # Từ láy / nhấn mạnh 2 lần tự nhiên phải được giữ nguyên 100%
    assert collapse_consecutive_repeats("nhanh nhanh lên, từ từ thôi, đi đi lại lại") == (
        "nhanh nhanh lên, từ từ thôi, đi đi lại lại"
    )


def test_vietnamese_hotwords_filter_removes_english_handles():
    assert not is_valid_vietnamese_name("clouds migen")
    assert not is_valid_vietnamese_name("manhpo")
    assert not is_valid_vietnamese_name("admin")
    assert is_valid_vietnamese_name("Trần Đức Mạnh")
    assert is_valid_vietnamese_name("anh Mạnh")

    hw = filter_vietnamese_hotwords(["clouds migen", "manhpo", "Trần Đức Mạnh", "anh Mạnh", "Nguyễn Thị Lan"])
    assert hw == "Trần Đức Mạnh, anh Mạnh, Nguyễn Thị Lan"
    assert is_prompt_echo("Trần Đức Mạnh.", "Bản ghi cuộc trò chuyện.", hw)
    assert not is_prompt_echo("Mạnh phụ trách phần backend.", "Bản ghi cuộc trò chuyện.", hw)


def test_stt_vram_unload_and_reload():
    class DummyCT2:
        model_is_loaded = True

        def unload_model(self):
            self.model_is_loaded = False

        def load_model(self):
            self.model_is_loaded = True

    class DummyWhisper:
        def __init__(self):
            self.model = DummyCT2()

    class DummyProvider:
        name = "faster-whisper/large-v3"

        def __init__(self):
            self.model = DummyWhisper()

    prev = stt_pkg._provider
    try:
        stt_pkg._provider = DummyProvider()
        unload_stt_provider()
        assert stt_pkg._provider.model.model.model_is_loaded is False
        provider = stt_pkg.get_stt_provider()
        assert provider.model.model.model_is_loaded is True
    finally:
        stt_pkg._provider = prev


def test_audio_preprocess_in_ram_keeps_disk_file_untouched(tmp_path: Path):
    sr = 16000
    t = np.arange(sr * 2, dtype=np.float64) / sr
    # 40 Hz hum + quiet voice
    sig = (0.08 * np.sin(2 * np.pi * 40.0 * t) + 0.015 * np.sin(2 * np.pi * 400.0 * t)).astype(np.float32)
    wav_path = tmp_path / "orig.wav"
    pcm = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

    sha_before = hashlib.sha256(wav_path.read_bytes()).hexdigest()
    out = preprocess_audio_for_stt(wav_path, sample_rate=sr)
    sha_after = hashlib.sha256(wav_path.read_bytes()).hexdigest()

    assert sha_before == sha_after
    assert out.dtype == np.float32 and out.size == sig.size
    assert float(np.max(np.abs(out))) <= 0.9801

    # Silence / muted mic noise is NOT amplified
    muted = np.full(sr * 2, 0.0002, dtype=np.float32)
    out_muted = preprocess_audio_for_stt(muted, sample_rate=sr)
    assert float(np.max(np.abs(out_muted))) < 0.001


def test_polish_transcript_preserves_metadata_and_endpoint(client, monkeypatch):
    assert POLISH_MODEL == "gemini-3.5-flash-lite"
    u = register(client, "polish@meetflow.vn", "Trần Đức Mạnh")
    ws = client.post("/api/workspaces", json={"name": "Nhóm KLTN"}, headers=auth(u)).json()

    from app.core.database import SessionLocal

    with SessionLocal() as db:
        m = Meeting(
            workspace_id=ws["id"],
            title="Họp thử nghiệm Online",
            meeting_date="2026-11-23",
            source_type="online",
            status=MeetingStatus.TRANSCRIBED,
            progress=100,
            created_by=u["_user"]["id"],
        )
        db.add(m)
        db.flush()
        orig_segments = [
            {
                "start": 1.2,
                "end": 4.5,
                "speaker": "Trần Đức Mạnh",
                "speaker_id": u["_user"]["id"],
                "track_id": 101,
                "rms": 0.145,
                "text": "chúng ta dùng mô hình lát v3 qua nơ rốc",
            },
            {
                "start": 5.0,
                "end": 8.1,
                "speaker": "Nguyễn Thị Lan",
                "speaker_id": 999,
                "track_id": 102,
                "rms": 0.122,
                "text": "câu này giữ nguyên nếu mô hình trả rỗng",
            },
        ]
        db.add(
            Transcript(
                meeting_id=m.id,
                segments=orig_segments,
                full_text="Trần Đức Mạnh: chúng ta dùng mô hình lát v3 qua nơ rốc\nNguyễn Thị Lan: câu này giữ nguyên nếu mô hình trả rỗng",
                language="vi",
                stt_model="faster-whisper/large-v3",
                duration_sec=8.1,
                processing_sec=1.5,
                edited=False,
            )
        )
        db.commit()
        mid = m.id

    class FakeGemini:
        def generate_json(self, system_prompt, user_prompt, schema):
            return {
                "segments": [
                    {"index": 0, "text": "Trần Đức Mạnh: Chúng ta dùng mô hình large-v3 qua Ngrok."},
                    {"index": 1, "text": ""},
                ]
            }

    monkeypatch.setattr(transcript_polish, "_build_provider", lambda: FakeGemini())
    r = client.post(f"/api/meetings/{mid}/polish-transcript", headers=auth(u))
    assert r.status_code == 200, r.text
    body = r.json()
    tr = body["transcript"]
    assert tr["edited"] is True
    assert len(tr["segments"]) == 2
    assert tr["segments"][0]["text"] == "Chúng ta dùng mô hình large-v3 qua Ngrok."
    assert tr["segments"][1]["text"] == "câu này giữ nguyên nếu mô hình trả rỗng"
    assert tr["segments"][0]["speaker"] == "Trần Đức Mạnh"
    assert tr["segments"][1]["speaker"] == "Nguyễn Thị Lan"
    assert (tr["segments"][0]["start"], tr["segments"][0]["end"]) == (1.2, 4.5)
    assert (tr["segments"][1]["start"], tr["segments"][1]["end"]) == (5.0, 8.1)

    # LLMError trả HTTP 502 rõ ràng, không làm hỏng dữ liệu cũ
    class BrokenGemini:
        def generate_json(self, system_prompt, user_prompt, schema):
            raise LLMError("Chưa cấu hình GEMINI_API_KEY")

    monkeypatch.setattr(transcript_polish, "_build_provider", lambda: BrokenGemini())
    r_err = client.post(f"/api/meetings/{mid}/polish-transcript", headers=auth(u))
    assert r_err.status_code == 502

    # Kiểm tra trực tiếp hàm dịch vụ bảo toàn cả speaker_id, track_id, rms
    direct = polish_transcript_segments(orig_segments, ["Trần Đức Mạnh"], provider=FakeGemini())
    assert direct[0]["speaker_id"] == u["_user"]["id"]
    assert direct[0]["track_id"] == 101
    assert direct[0]["rms"] == 0.145


def test_livekit_persistent_client_reuses_and_retries_once_on_transport_error(monkeypatch):
    calls = {"n": 0}

    class FakeResp:
        status_code = 200
        content = b"{}"
        text = "{}"

        def json(self):
            return {"participants": [{"joined_at": "5", "identity": "7"}]}

    class FlakyClient:
        is_closed = False

        def close(self):
            self.is_closed = True

        def post(self, url, json=None, headers=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ConnectError("stale socket")
            return FakeResp()

    monkeypatch.setattr(LiveKitAPI, "_build_client", staticmethod(lambda: FlakyClient()))
    lk = LiveKitAPI()
    c1 = lk._get_client()
    assert lk._get_client() is c1
    assert lk.participant_ids("room-1") == [7]
    assert calls["n"] == 2
    assert c1.is_closed is True
    lk.close()
