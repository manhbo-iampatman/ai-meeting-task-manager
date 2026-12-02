"""Rà soát 01/12 — Online Meeting:

- 🟡 #3: nhận dạng ghi âm của MỘT người bị lỗi thì trước đây chỉ ghi log, bản ghi thiếu lời người đó mà không
  ai biết. Giờ lưu lỗi theo từng người (`meeting_tracks.stt_error`), trang cuộc họp cảnh báo + nút thử lại.
- ⚪ #5: nhãn "đã dùng Whisper dự phòng" lấy theo người CUỐI CÙNG. Giờ chỉ cần một người dùng dự phòng là
  cả bản ghi mang nhãn dự phòng.
"""

import pytest
from fastapi import HTTPException

from app.ai.stt.fallback import merge_model_labels
from app.core.database import SessionLocal
from app.models import MeetingTrack
from app.services import meeting_service
from app.workers import online_jobs
from tests.conftest import auth
from tests.test_rooms import FakeSTT, _open, _record, _setup, fake_ai, fake_livekit, fake_queue  # noqa: F401

CLOUD = "elevenlabs/scribe_v3"
FALLBACK = "faster-whisper/large-v3 (dự phòng: elevenlabs/scribe_v3 lỗi)"


class ScriptedSTT(FakeSTT):
    """Như FakeSTT, thêm dòng điều khiển trong "file ghi âm":
    `#ERROR` → lỗi (chỉ `fail_times` lần đầu) · `#FALLBACK` → trả nhãn Whisper dự phòng."""

    def __init__(self, fail_times: int = 99):
        self.fail_times = fail_times
        self.calls = 0

    def transcribe(self, audio_path, language="vi", on_progress=None, initial_prompt=None):
        with open(audio_path, encoding="utf-8") as f:
            content = f.read()
        if "#ERROR" in content and self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("ElevenLabs hết hạn mức")
        result = super().transcribe(audio_path, language, on_progress, initial_prompt)
        result.model = FALLBACK if "#FALLBACK" in content else CLOUD
        return result


@pytest.fixture
def stt(monkeypatch, fake_ai):  # noqa: F811
    s = ScriptedSTT()
    monkeypatch.setattr(online_jobs, "get_stt_provider", lambda: s)
    # Không thử "cứu" file bằng ffmpeg trong test
    monkeypatch.setattr(online_jobs.audio_mix, "transcode_safe_wav", lambda src, dest: False)
    return s


def _meeting(client, nam_script: str, lan_script: str):
    nam, lan, ws = _setup(client)
    code = _open(client, nam, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(nam))
    _record(client, nam, code, nam_script)
    lan_track = _record(client, lan, code, lan_script)
    mid = client.post(f"/api/rooms/{code}/end", headers=auth(nam)).json()["meeting_id"]
    return nam, lan, mid, lan_track


def _tracks(client, who, mid) -> dict[str, dict]:
    return {t["speaker_name"]: t for t in client.get(f"/api/meetings/{mid}", headers=auth(who)).json()["tracks"]}


# ---------- #3: lỗi của một người không còn bị bỏ qua im lặng ----------


def test_one_failed_track_is_recorded_and_shown(client, stt):
    nam, _, mid, _ = _meeting(client, "0|3|Chào mọi người.", "#ERROR\n4|6|Dạ em chào anh.")
    res = online_jobs.process_online_meeting_job(mid)
    assert len(res["errors"]) == 1

    d = client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()
    assert d["status"] == "transcribed"  # vẫn có bản ghi của Nam
    assert [s["speaker"] for s in d["transcript"]["segments"]] == ["Nguyễn Văn Nam"]
    tracks = {t["speaker_name"]: t for t in d["tracks"]}
    assert "ElevenLabs hết hạn mức" in tracks["Trần Thị Lan"]["stt_error"]
    assert tracks["Trần Thị Lan"]["merged"] is False and tracks["Trần Thị Lan"]["pending"] is False
    assert tracks["Nguyễn Văn Nam"]["stt_error"] is None


def test_retry_failed_track_adds_the_missing_speech(client, stt, fake_queue):  # noqa: F811
    stt.fail_times = 1  # lỗi tạm thời: lần sau nhận dạng được
    nam, lan, mid, lan_track = _meeting(client, "0|3|Chào mọi người.", "#ERROR\n4|6|Dạ em chào anh.")
    online_jobs.process_online_meeting_job(mid)

    # Chỉ người duyệt được bấm "Thử lại phần của Lan"
    assert client.post(f"/api/meetings/{mid}/tracks/{lan_track}/merge", headers=auth(lan)).status_code == 403
    r = client.post(f"/api/meetings/{mid}/tracks/{lan_track}/merge", headers=auth(nam))
    assert r.status_code == 200
    assert {t["speaker_name"]: t["stt_error"] for t in r.json()["tracks"]}["Trần Thị Lan"] is None  # đang thử lại
    assert fake_queue["late"] == [(lan_track, True)]

    assert online_jobs.process_late_track_job(lan_track, force=True)["merged"] is True
    d = client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()
    assert [s["speaker"] for s in d["transcript"]["segments"]] == ["Nguyễn Văn Nam", "Trần Thị Lan"]
    assert all(t["stt_error"] is None and t["merged"] for t in d["tracks"])


def test_retry_that_fails_again_shows_the_error_again(client, stt):
    nam, _, mid, lan_track = _meeting(client, "0|3|Chào mọi người.", "#ERROR\n4|6|Dạ em chào anh.")
    online_jobs.process_online_meeting_job(mid)
    client.post(f"/api/meetings/{mid}/tracks/{lan_track}/merge", headers=auth(nam))

    res = online_jobs.process_late_track_job(lan_track, force=True)
    assert "ElevenLabs hết hạn mức" in res["error"]
    assert "ElevenLabs hết hạn mức" in _tracks(client, nam, mid)["Trần Thị Lan"]["stt_error"]


def test_retry_keeps_error_when_queue_is_down(client, stt, monkeypatch):
    nam, _, mid, lan_track = _meeting(client, "0|3|Chào mọi người.", "#ERROR\n4|6|Dạ em chào anh.")
    online_jobs.process_online_meeting_job(mid)

    def redis_down(track_id, force=False):
        raise HTTPException(503, "Không kết nối được hàng đợi (Redis)")

    monkeypatch.setattr(meeting_service, "enqueue_late_track", redis_down)
    assert client.post(f"/api/meetings/{mid}/tracks/{lan_track}/merge", headers=auth(nam)).status_code == 503
    assert "ElevenLabs hết hạn mức" in _tracks(client, nam, mid)["Trần Thị Lan"]["stt_error"]


def test_retrying_whole_meeting_clears_old_track_errors(client, stt):
    nam, _, mid, _ = _meeting(client, "0|3|Chào mọi người.", "#ERROR\n4|6|Dạ em chào anh.")
    stt.fail_times = 1
    online_jobs.process_online_meeting_job(mid)
    assert _tracks(client, nam, mid)["Trần Thị Lan"]["stt_error"]

    online_jobs.process_online_meeting_job(mid)  # như bấm "Thử lại" cả cuộc họp
    assert _tracks(client, nam, mid)["Trần Thị Lan"]["stt_error"] is None


# ---------- #5: nhãn Whisper dự phòng không lấy theo người cuối ----------


def test_merge_model_labels():
    assert merge_model_labels() is None
    assert merge_model_labels(None, None) is None
    assert merge_model_labels(CLOUD, None) == CLOUD
    assert merge_model_labels(FALLBACK, CLOUD) == FALLBACK
    assert merge_model_labels(CLOUD, FALLBACK) == FALLBACK


@pytest.mark.parametrize(
    ("nam_script", "lan_script"),
    [
        ("#FALLBACK\n0|3|Chào mọi người.", "4|6|Dạ em chào anh."),  # người ĐẦU dùng dự phòng (lỗi cũ: mất cảnh báo)
        ("0|3|Chào mọi người.", "#FALLBACK\n4|6|Dạ em chào anh."),  # người cuối dùng dự phòng
    ],
)
def test_fallback_label_if_any_speaker_used_fallback(client, stt, nam_script, lan_script):
    nam, _, mid, _ = _meeting(client, nam_script, lan_script)
    online_jobs.process_online_meeting_job(mid)
    d = client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()
    assert d["transcript"]["stt_model"] == FALLBACK


def test_no_fallback_label_when_everyone_used_cloud(client, stt):
    nam, _, mid, _ = _meeting(client, "0|3|Chào mọi người.", "4|6|Dạ em chào anh.")
    online_jobs.process_online_meeting_job(mid)
    assert client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()["transcript"]["stt_model"] == CLOUD


def test_late_track_keeps_fallback_warning_of_earlier_speakers(client, stt):
    nam, _, mid, lan_track = _meeting(client, "#FALLBACK\n0|3|Chào mọi người.", "4|6|Dạ em chào anh.")
    online_jobs.process_online_meeting_job(mid)
    with SessionLocal() as db:  # phần ghi âm đến muộn của Lan (nhận dạng bằng đám mây bình thường)
        t = db.get(MeetingTrack, lan_track)
        with online_jobs.track_abspath(t).open("ab") as f:
            f.write("8|10|Thứ Sáu em gửi ạ.\n".encode())
        t.size += 30
        db.commit()
    assert online_jobs.process_late_track_job(lan_track)["merged"] is True
    assert client.get(f"/api/meetings/{mid}", headers=auth(nam)).json()["transcript"]["stt_model"] == FALLBACK
