"""Tests for Critical/High security & backend logic fixes: S1, S5, L1, L2, L3, L4."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace as NS
import wave

import av
import numpy as np
import pytest
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError

from app.ai import audio_mix
from app.ai.audio_preprocess import preprocess_audio_for_stt
from app.ai.audio_safe import (
    UnsafeAudioError,
    detect_audio_format,
    is_playlist_file,
    is_playlist_payload,
    safe_open_audio,
    validate_safe_path_syntax,
)
from app.ai.stt.base import Segment, TranscriptResult
from app.ai.stt.faster_whisper_provider import FasterWhisperProvider
from app.api.routes import meetings as meetings_route
from app.core import livekit as lk
from app.core import queue as queue_mod
from app.core.database import SessionLocal, engine
from app.models import (
    ExtractedTask,
    ExtractedTaskStatus,
    Meeting,
    MeetingRoom,
    MeetingStatus,
    MeetingSummary,
    MeetingTrack,
    RoomStatus,
    Transcript,
)
from app.services import meeting_service as svc
from app.services import room_service
from app.workers import jobs, online_jobs
from tests.conftest import auth, register
from tests.test_rooms import FakeLiveKit, _open, _record
from tests.test_summarize import LLM_ANSWER, TRANSCRIPT, FakeLLM, _run_job


def _make_real_webm(path: Path, seconds: float = 0.5, sr: int = 48000) -> None:
    with av.open(str(path), "w", format="webm") as out:
        st = out.add_stream("libopus", rate=sr)
        st.layout = "mono"
        t = np.arange(int(sr * seconds)) / sr
        pcm = (0.25 * np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16)
        for i in range(0, len(pcm), 960):
            frame = av.AudioFrame.from_ndarray(pcm[i : i + 960].reshape(1, -1), format="s16", layout="mono")
            frame.rate = sr
            for pkt in st.encode(frame):
                out.mux(pkt)
        for pkt in st.encode(None):
            out.mux(pkt)


def _make_real_wav(path: Path, seconds: float = 0.5, sr: int = 16000) -> None:
    t = np.arange(int(sr * seconds), dtype=np.float64) / sr
    pcm = (0.25 * np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


# =============================================================================
# S1 — PyAV ffconcat / playlist blocking + per-workspace audio directory
# =============================================================================


def test_s1_audio_safe_blocks_ffconcat_playlists_and_polyglots_while_allowing_real_audio(tmp_path: Path):
    real_webm = tmp_path / "victim.webm"
    real_wav = tmp_path / "sample.wav"
    _make_real_webm(real_webm)
    _make_real_wav(real_wav)

    # Real containers pass magic-byte detection and open safely
    assert detect_audio_format(real_webm) == "matroska"
    assert detect_audio_format(real_wav) == "wav"
    with safe_open_audio(real_webm) as c:
        assert "matroska" in c.format.name.lower()
    with safe_open_audio(real_wav) as c:
        assert "wav" in c.format.name.lower()

    # Real ffconcat exploit payload pointing to sibling victim.webm
    ffconcat_file = tmp_path / "attacker.webm"
    ffconcat_payload = f"ffconcat version 1.0\nfile {real_webm.name}\n"
    ffconcat_file.write_text(ffconcat_payload, encoding="utf-8")

    assert is_playlist_payload(ffconcat_payload.encode()) is True
    assert is_playlist_file(ffconcat_file) is True
    with pytest.raises(UnsafeAudioError):
        safe_open_audio(ffconcat_file)

    # fix_webm_duration MUST refuse ffconcat and leave file untouched (never remux victim audio!)
    assert svc.fix_webm_duration(ffconcat_file) is False
    assert ffconcat_file.read_text(encoding="utf-8") == ffconcat_payload

    # preprocess_audio_for_stt MUST raise UnsafeAudioError (ValueError)
    with pytest.raises(UnsafeAudioError):
        preprocess_audio_for_stt(ffconcat_file)

    # audio_mix MUST refuse ffconcat
    assert audio_mix.load_audio(ffconcat_file) is None
    assert audio_mix.mix_files([(ffconcat_file, 0.0)], tmp_path / "out.webm") == (False, 0.0)

    # FasterWhisperProvider MUST reject ffconcat BEFORE WhisperModel.transcribe is ever called!
    called = {"n": 0}

    class GuardedModel:
        def transcribe(self, audio_input, **kwargs):
            called["n"] += 1
            return iter([]), NS(language="vi", duration=0.0)

    provider = object.__new__(FasterWhisperProvider)
    provider.name = "faster-whisper/test"
    provider.model = GuardedModel()

    with pytest.raises(UnsafeAudioError):
        provider.transcribe(ffconcat_file)
    assert called["n"] == 0

    # Valid real WAV goes through preprocess_audio_for_stt -> np.ndarray (never raw file path)
    prepared = provider._prepare_audio_input(real_wav)
    assert isinstance(prepared, np.ndarray) and prepared.size > 0

    # ID3v2 + ffconcat polyglot, HLS, DASH, SDP, PLS, and FFmpeg protocol URLs MUST all be rejected
    polyglot = tmp_path / "poly.mp3"
    polyglot.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00" + ffconcat_payload.encode())
    assert is_playlist_file(polyglot) is True
    with pytest.raises(UnsafeAudioError):
        safe_open_audio(polyglot)
    with pytest.raises(UnsafeAudioError):
        provider.transcribe(polyglot)

    for idx, payload in enumerate(
        [
            b"#EXTM3U\n#EXT-X-VERSION:3\nvictim.webm\n",
            b"# comment\nffconcat version 1.0\nfile victim.webm\n",
            b'<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011"></MPD>',
            b"[playlist]\nFile1=victim.webm\n",
            b"v=0\no=- 0 0 IN IP4 127.0.0.1\ns=Session\n",
            b";FFMETADATA1\ntitle=evil\n",
        ]
    ):
        p = tmp_path / f"bad_{idx}.webm"
        p.write_bytes(payload)
        with pytest.raises(UnsafeAudioError):
            safe_open_audio(p)

    for bad_uri in ("http://127.0.0.1:8000/a.mp3", "concat:victim.webm|victim.webm", "pipe:0", "file:victim.webm"):
        with pytest.raises(UnsafeAudioError):
            validate_safe_path_syntax(bad_uri)
        with pytest.raises(UnsafeAudioError):
            provider.transcribe(bad_uri)


def test_s1_upload_rejects_playlists_and_uses_per_workspace_subdir(client, monkeypatch, tmp_path: Path):
    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", lambda *a, **kw: None)

    alice = register(client, "alice_s1@example.com", "Nguyễn Alice")
    bob = register(client, "bob_s1@example.com", "Trần Bob")
    ws_alice = client.post("/api/workspaces", json={"name": "Nhóm Alice"}, headers=auth(alice)).json()
    ws_bob = client.post("/api/workspaces", json={"name": "Nhóm Bob"}, headers=auth(bob)).json()

    real_webm = tmp_path / "alice.webm"
    _make_real_webm(real_webm)
    r_ok = client.post(
        f"/api/workspaces/{ws_alice['id']}/meetings",
        data={"title": "Họp bí mật Alice", "meeting_date": "2026-11-16"},
        files={"file": ("secret.webm", real_webm.read_bytes(), "audio/webm")},
        headers=auth(alice),
    )
    assert r_ok.status_code == 201, r_ok.text
    mid_alice = r_ok.json()["id"]

    # Stored in per-workspace subdirectory, NOT flat uploads/meetings/
    expected_path = svc.upload_root() / "meetings" / str(ws_alice["id"]) / f"{mid_alice}.webm"
    flat_path = svc.upload_root() / "meetings" / f"{mid_alice}.webm"
    assert expected_path.exists()
    assert not flat_path.exists()

    # Uploading ffconcat / HLS / DASH / ID3+ffconcat MUST be rejected immediately with HTTP 400
    for name, body in [
        ("steal.webm", f"ffconcat version 1.0\nfile {mid_alice}.webm\n".encode()),
        ("hls.mp3", b"#EXTM3U\n#EXT-X-TARGETDURATION:10\nsecret.webm\n"),
        ("dash.mp4", b'<?xml version="1.0"?><MPD></MPD>'),
        ("poly.mp3", b"ID3\x03\x00\x00\x00\x00\x00\x00ffconcat version 1.0\nfile secret.webm\n"),
    ]:
        r_bad = client.post(
            f"/api/workspaces/{ws_bob['id']}/meetings",
            data={"title": "Attack", "meeting_date": "2026-11-16"},
            files={"file": (name, body, "audio/webm")},
            headers=auth(bob),
        )
        assert r_bad.status_code == 400, (name, r_bad.status_code, r_bad.text)

    # No attack files left on disk in Bob's workspace dir
    bob_dir = svc.upload_root() / "meetings" / str(ws_bob["id"])
    assert not bob_dir.exists() or list(bob_dir.iterdir()) == []

    # Backward compatibility for legacy flat audio_path + path traversal protection
    with SessionLocal() as db:
        m = db.get(Meeting, mid_alice)
        assert svc.audio_abspath(m) == expected_path.resolve()
        m.audio_path = f"meetings/{mid_alice}.webm"
        assert svc.audio_abspath(m) == (svc.upload_root().resolve() / "meetings" / f"{mid_alice}.webm")
        m.audio_path = "../../etc/passwd"
        assert svc.audio_abspath(m) is None


# =============================================================================
# S5 — All 6 meeting routes enforce require_reviewer
# =============================================================================


def test_s5_all_six_meeting_routes_require_reviewer(client, monkeypatch):
    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", lambda *a, **kw: None)

    owner = register(client, "owner_s5@example.com", "Nguyễn Trưởng Nhóm")
    creator = register(client, "creator_s5@example.com", "Trần Người Tạo")
    member = register(client, "member_s5@example.com", "Lê Thành Viên")
    stranger = register(client, "stranger_s5@example.com", "Người Ngoài")

    ws = client.post("/api/workspaces", json={"name": "Nhóm S5"}, headers=auth(owner)).json()
    for u in (creator, member):
        client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(u))

    # Creator uploads audio meeting -> transcribe -> summarize
    r = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp S5", "meeting_date": "2026-11-16"},
        files={"file": ("hop.mp3", b"ID3" + b"\x00" * 100, "audio/mpeg")},
        headers=auth(creator),
    )
    assert r.status_code == 201, r.text
    mid = r.json()["id"]

    class SimpleSTT:
        name = "fake-whisper"

        def transcribe(self, audio_path, language="vi", on_progress=None, initial_prompt=None):
            segs = [Segment(0.0, 2.0, "Chào mọi người.")]
            return TranscriptResult(text="Chào mọi người.", segments=segs, duration_sec=2.0, processing_sec=0.1, model=self.name)

    monkeypatch.setattr(jobs, "get_stt_provider", lambda: SimpleSTT())
    jobs.process_meeting_job(mid)

    polish_calls = {"n": 0}

    def fake_polish(segments, member_names):
        polish_calls["n"] += 1
        return segments

    monkeypatch.setattr(meetings_route, "polish_transcript_segments", fake_polish)

    # Regular member still has read-only access
    assert client.get(f"/api/meetings/{mid}", headers=auth(member)).status_code == 200
    assert client.get(f"/api/meetings/{mid}", headers=auth(member)).json()["can_review"] is False
    assert client.get(f"/api/meetings/{mid}/audio-ticket", headers=auth(member)).status_code == 200

    # Regular member MUST get 403 on ALL 6 mutating/expensive routes
    assert client.patch(f"/api/meetings/{mid}", json={"title": "Hacked"}, headers=auth(member)).status_code == 403
    assert client.put(
        f"/api/meetings/{mid}/transcript", json={"segments": [{"text": "Hacked"}]}, headers=auth(member)
    ).status_code == 403
    assert client.post(f"/api/meetings/{mid}/polish-transcript", headers=auth(member)).status_code == 403
    assert polish_calls["n"] == 0  # Gemini MUST NOT be invoked for unauthorized member!
    assert client.post(f"/api/meetings/{mid}/summarize", headers=auth(member)).status_code == 403
    assert client.post(f"/api/meetings/{mid}/retry", headers=auth(member)).status_code == 403
    assert client.delete(f"/api/meetings/{mid}", headers=auth(member)).status_code == 403

    # Stranger MUST get 404 on ALL 6 routes (never leak existence with 403)
    assert client.patch(f"/api/meetings/{mid}", json={"title": "X"}, headers=auth(stranger)).status_code == 404
    assert client.put(
        f"/api/meetings/{mid}/transcript", json={"segments": [{"text": "X"}]}, headers=auth(stranger)
    ).status_code == 404
    assert client.post(f"/api/meetings/{mid}/polish-transcript", headers=auth(stranger)).status_code == 404
    assert client.post(f"/api/meetings/{mid}/summarize", headers=auth(stranger)).status_code == 404
    assert client.post(f"/api/meetings/{mid}/retry", headers=auth(stranger)).status_code == 404
    assert client.delete(f"/api/meetings/{mid}", headers=auth(stranger)).status_code == 404

    # Creator is allowed to rename, edit transcript, polish, summarize
    assert client.patch(f"/api/meetings/{mid}", json={"title": "Họp S5 (đổi tên)"}, headers=auth(creator)).status_code == 200
    assert client.put(
        f"/api/meetings/{mid}/transcript", json={"segments": [{"text": "Chào mọi người nhé."}]}, headers=auth(creator)
    ).status_code == 200
    assert client.post(f"/api/meetings/{mid}/polish-transcript", headers=auth(creator)).status_code == 200
    assert polish_calls["n"] == 1
    assert client.post(f"/api/meetings/{mid}/summarize", headers=auth(creator)).status_code == 200

    # Reset back to transcribed so owner can retry & delete
    with SessionLocal() as db:
        db.get(Meeting, mid).status = MeetingStatus.TRANSCRIBED
        db.commit()
    assert client.post(f"/api/meetings/{mid}/retry", headers=auth(owner)).status_code == 200
    assert client.delete(f"/api/meetings/{mid}", headers=auth(owner)).status_code == 204


# =============================================================================
# L1 — retry_meeting atomic clear_ai_results & locked Redis error recovery
# =============================================================================


def _make_reviewed_meeting(client, monkeypatch, owner, ws) -> int:
    class SimpleSTT:
        name = "fake-whisper"

        def transcribe(self, audio_path, language="vi", on_progress=None, initial_prompt=None):
            segs = [Segment(0.0, 3.0, "Lan viết chương hai, nộp trước thứ Sáu tuần này nhé.")]
            return TranscriptResult(text=segs[0].text, segments=segs, duration_sec=3.0, processing_sec=0.1, model=self.name)

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", lambda *a, **kw: None)
    r = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp L1", "meeting_date": "2026-11-16"},
        files={"file": ("hop.mp3", b"ID3" + b"\x00" * 100, "audio/mpeg")},
        headers=auth(owner),
    )
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    monkeypatch.setattr(jobs, "get_stt_provider", lambda: SimpleSTT())
    jobs.process_meeting_job(mid)
    _run_job(monkeypatch, mid, FakeLLM())
    return mid


def test_l1_retry_clears_ai_results_atomically_before_redis_enqueue_and_never_wipes_new_results(client, monkeypatch):
    owner = register(client, "owner_l1@example.com", "Nguyễn Văn Nam")
    ws = client.post("/api/workspaces", json={"name": "Nhóm L1"}, headers=auth(owner)).json()
    mid = _make_reviewed_meeting(client, monkeypatch, owner, ws)

    def worker_observes_cleared_and_writes_new_summary(func_path, meeting_id, **kwargs):
        with SessionLocal() as wdb:
            m = wdb.get(Meeting, meeting_id)
            assert m.status == MeetingStatus.QUEUED
            assert m.job_id == kwargs["job_id"]
            # MUST ALREADY be cleared in DB BEFORE Redis enqueue ran!
            assert wdb.scalar(select(MeetingSummary).where(MeetingSummary.meeting_id == meeting_id)) is None
            assert wdb.scalars(select(ExtractedTask).where(ExtractedTask.meeting_id == meeting_id)).all() == []

            # Simulate ultra-fast pipeline producing a brand-new summary before retry_meeting returns
            wdb.add(
                MeetingSummary(
                    meeting_id=meeting_id,
                    summary={"topic": "Biên bản mới từ worker", "key_points": [], "decisions": [], "open_issues": []},
                    llm_model="fast-llm",
                )
            )
            m.status = MeetingStatus.REVIEW
            m.progress = 100
            wdb.commit()

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", worker_observes_cleared_and_writes_new_summary)
    r = client.post(f"/api/meetings/{mid}/retry", headers=auth(owner))
    assert r.status_code == 200, r.text
    body = r.json()
    # retry_meeting MUST NOT wipe the brand-new summary produced by the fast worker
    assert body["status"] == MeetingStatus.REVIEW
    assert body["summary"] is not None and body["summary"]["topic"] == "Biên bản mới từ worker"


def test_l1_redis_failure_during_concurrent_delete_never_500s(client, monkeypatch):
    owner = register(client, "owner_l1_del@example.com", "Nguyễn Văn Nam")
    ws = client.post("/api/workspaces", json={"name": "Nhóm L1 Del"}, headers=auth(owner)).json()

    # 1. retry_meeting: concurrent delete during Redis timeout -> 503 (NOT 500 StaleDataError)
    mid1 = _make_reviewed_meeting(client, monkeypatch, owner, ws)

    def delete_then_redis_error(func_path, meeting_id, **kwargs):
        with SessionLocal() as other:
            target = other.get(Meeting, meeting_id)
            if target is not None:
                other.delete(target)
                other.commit()
        raise ConnectionError("Redis timeout")

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", delete_then_redis_error)
    r1 = client.post(f"/api/meetings/{mid1}/retry", headers=auth(owner))
    assert r1.status_code == 503

    # 2. summarize_meeting: concurrent delete during Redis timeout -> 503 (NOT 500 StaleDataError)
    mid2 = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp text L1", "meeting_date": "2026-11-16", "text": TRANSCRIPT},
        headers=auth(owner),
    ).json()["id"]
    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", delete_then_redis_error)
    r2 = client.post(f"/api/meetings/{mid2}/summarize", headers=auth(owner))
    assert r2.status_code == 503

    # 3. create_meeting: concurrent delete during Redis timeout -> 404 (NOT 500 StaleDataError/ObjectDeletedError)
    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", delete_then_redis_error)
    r3 = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp bị xóa lúc tạo", "meeting_date": "2026-11-16"},
        files={"file": ("a.mp3", b"ID3" + b"\x00" * 50, "audio/mpeg")},
        headers=auth(owner),
    )
    assert r3.status_code == 404

    # 4. retry_meeting with Redis down (no delete) restores status + summary + drafts atomically
    mid4 = _make_reviewed_meeting(client, monkeypatch, owner, ws)
    observed_statuses: list[str] = []

    def fail_redis_only(func_path, meeting_id, **kwargs):
        with SessionLocal() as other:
            observed_statuses.append(other.get(Meeting, meeting_id).status)
        raise ConnectionError("Redis down")

    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", fail_redis_only)
    r4 = client.post(f"/api/meetings/{mid4}/retry", headers=auth(owner))
    assert r4.status_code == 503
    assert observed_statuses == [MeetingStatus.QUEUED]
    d4 = client.get(f"/api/meetings/{mid4}", headers=auth(owner)).json()
    assert d4["status"] == MeetingStatus.REVIEW
    assert d4["summary"] is not None and d4["summary"]["topic"] == LLM_ANSWER["summary"]["topic"]
    assert len(d4["extracted_tasks"]) == 3


# =============================================================================
# L2 — delete_meeting canonical lock order & disk deletion AFTER commit
# =============================================================================


def test_l2_delete_meeting_preserves_files_on_commit_error_and_uses_canonical_lock_order(client, monkeypatch):
    fake_lk = FakeLiveKit()
    monkeypatch.setattr(lk, "get_livekit", lambda: fake_lk)
    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", lambda *a, **kw: None)

    owner = register(client, "owner_l2@example.com", "Nguyễn Văn Nam")
    ws = client.post("/api/workspaces", json={"name": "Nhóm L2"}, headers=auth(owner)).json()
    code = _open(client, owner, ws)["code"]
    client.post(f"/api/rooms/{code}/recording/start", headers=auth(owner))
    tid = _record(client, owner, code, "0|2|Xin chào.")
    mid = client.post(f"/api/rooms/{code}/end", headers=auth(owner)).json()["meeting_id"]

    # Also attach a mixed audio file on disk
    mixed_dir = svc.upload_root() / "meetings" / str(ws["id"])
    mixed_dir.mkdir(parents=True, exist_ok=True)
    mixed_file = mixed_dir / f"{mid}.webm"
    mixed_file.write_bytes(b"\x1aE\xdf\xa3dummy-mix")
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        m.audio_path = str(mixed_file.relative_to(svc.upload_root()))
        track_path = room_service.track_abspath(db.get(MeetingTrack, tid))
        db.commit()
    assert mixed_file.exists() and track_path.exists()

    # 1. If db.commit() fails during delete_meeting, disk audio & track files MUST stay intact!
    from sqlalchemy.orm import Session as SASession

    real_commit = SASession.commit

    def failing_commit(self):
        if any(isinstance(obj, Meeting) and obj.id == mid for obj in self.deleted):
            raise OperationalError("COMMIT", {}, Exception("simulated commit failure"))
        return real_commit(self)

    monkeypatch.setattr(SASession, "commit", failing_commit)
    with pytest.raises(OperationalError):
        client.delete(f"/api/meetings/{mid}", headers=auth(owner))
    monkeypatch.setattr(SASession, "commit", real_commit)

    assert mixed_file.exists()
    assert track_path.exists()

    # 2. Verify canonical lock order: FOR UPDATE OF meeting_rooms -> meeting_tracks -> meetings
    lock_sqls: list[str] = []

    def _capture_sql(conn, cursor, statement, parameters, context, executemany):
        low = statement.lower()
        if "for update" in low:
            lock_sqls.append(low)

    event.listen(engine, "before_cursor_execute", _capture_sql)
    try:
        r_del = client.delete(f"/api/meetings/{mid}", headers=auth(owner))
    finally:
        event.remove(engine, "before_cursor_execute", _capture_sql)

    assert r_del.status_code == 204
    assert not mixed_file.exists()
    assert not track_path.exists()

    locked_tables = []
    for sql in lock_sqls:
        if "for update of meeting_rooms" in sql:
            locked_tables.append("meeting_rooms")
        elif "for update of meeting_tracks" in sql:
            locked_tables.append("meeting_tracks")
        elif "for update of meetings" in sql:
            locked_tables.append("meetings")
    assert locked_tables == ["meeting_rooms", "meeting_tracks", "meetings"], lock_sqls


def test_l2_concurrent_delete_meeting_and_try_finalize_never_deadlocks(client, monkeypatch):
    fake_lk = FakeLiveKit()
    monkeypatch.setattr(lk, "get_livekit", lambda: fake_lk)
    monkeypatch.setattr(queue_mod.meeting_queue, "enqueue", lambda *a, **kw: None)

    owner = register(client, "owner_l2_race@example.com", "Nguyễn Văn Nam")
    lan = register(client, "lan_l2_race@example.com", "Trần Thị Lan")
    ws = client.post("/api/workspaces", json={"name": "Nhóm L2 Race"}, headers=auth(owner)).json()
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(lan))

    for _ in range(3):
        code = _open(client, owner, ws)["code"]
        client.post(f"/api/rooms/{code}/recording/start", headers=auth(owner))
        _record(client, owner, code, "0|2|Chào mọi người.")
        lan_tid = _record(client, lan, code, "3|5|Em chào anh.", finish=False)
        mid = client.post(f"/api/rooms/{code}/end", headers=auth(owner)).json()["meeting_id"]

        barrier = threading.Barrier(2)

        def do_delete():
            barrier.wait(timeout=5)
            return client.delete(f"/api/meetings/{mid}", headers=auth(owner)).status_code

        def do_finish():
            barrier.wait(timeout=5)
            return client.post(f"/api/room-tracks/{lan_tid}/finish", headers=auth(lan)).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_del = pool.submit(do_delete)
            f_fin = pool.submit(do_finish)
            del_code = f_del.result(timeout=10)
            fin_code = f_fin.result(timeout=10)

        assert del_code == 204
        assert fin_code in (200, 404)


# =============================================================================
# L3 — process_online_meeting_job: mid-job track stays merged=False & fresh size
# =============================================================================


def test_l3_online_job_keeps_midjob_track_unmerged_refreshes_size_and_keeps_error_count(client, monkeypatch):
    nam = register(client, "nam_l3@example.com", "Nguyễn Văn Nam")
    lan = register(client, "lan_l3@example.com", "Trần Thị Lan")
    minh = register(client, "minh_l3@example.com", "Lê Quang Minh")
    ws = client.post("/api/workspaces", json={"name": "Nhóm L3"}, headers=auth(nam)).json()
    for u in (lan, minh):
        client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(u))

    now = datetime.now(UTC)
    with SessionLocal() as db:
        m = Meeting(
            workspace_id=ws["id"],
            title="Họp L3",
            meeting_date=date(2026, 11, 16),
            source_type="online",
            status=MeetingStatus.QUEUED,
            progress=0,
            created_by=nam["_user"]["id"],
        )
        db.add(m)
        db.flush()
        room = MeetingRoom(
            workspace_id=ws["id"],
            code=f"room-l3-{m.id}",
            title=m.title,
            host_id=nam["_user"]["id"],
            status=RoomStatus.ENDED,
            recording_started_at=now,
            recording_stopped_at=now,
            ended_at=now,
            meeting_id=m.id,
            finalized=True,
        )
        db.add(room)
        db.flush()

        root = svc.upload_root() / "rooms" / str(room.id)
        root.mkdir(parents=True, exist_ok=True)
        p1 = root / "t1.webm"
        p2 = root / "t2.webm"
        p3 = root / "t3.webm"
        p1.write_bytes(b"0|3|Nam noi cau dau tien.\n")
        p2.write_bytes(b"")  # size == 0 at start of job!
        p3.write_bytes(b"4|6|Minh noi cau mot.\n")

        t1 = MeetingTrack(
            room_id=room.id, meeting_id=m.id, user_id=nam["_user"]["id"], speaker_name="Nguyễn Văn Nam",
            started_at=now, audio_path=str(p1.relative_to(svc.upload_root())), audio_mime="audio/webm",
            size=p1.stat().st_size, next_seq=1, finished=True,
        )
        t2 = MeetingTrack(
            room_id=room.id, meeting_id=m.id, user_id=lan["_user"]["id"], speaker_name="Trần Thị Lan",
            started_at=now, audio_path=str(p2.relative_to(svc.upload_root())), audio_mime="audio/webm",
            size=0, next_seq=0, finished=False,
        )
        t3 = MeetingTrack(
            room_id=room.id, meeting_id=m.id, user_id=minh["_user"]["id"], speaker_name="Lê Quang Minh",
            started_at=now, audio_path=str(p3.relative_to(svc.upload_root())), audio_mime="audio/webm",
            size=p3.stat().st_size, next_seq=1, finished=False,
        )
        db.add_all([t1, t2, t3])
        db.commit()
        mid, t1_id, t2_id, t3_id = m.id, t1.id, t2.id, t3.id

    mixed_sources: list[Path] = []
    updated_t3_size = {"val": 0}

    class MidJobSTT:
        name = "fake-whisper"

        def transcribe(self, audio_path, language="vi", on_progress=None, initial_prompt=None):
            if Path(audio_path) == p1:
                # While T1 is transcribing:
                # - T2 (started at size==0) receives late audio chunks
                # - T3 (started at size>0, not yet transcribed) receives extra audio chunks
                with SessionLocal() as other:
                    p2.write_bytes(b"1|2|Lan den muon giua chung.\n")
                    row2 = other.get(MeetingTrack, t2_id)
                    row2.size = p2.stat().st_size
                    row2.next_seq = 1

                    with p3.open("ab") as f:
                        f.write(b"7|9|Minh noi them cau hai.\n")
                    row3 = other.get(MeetingTrack, t3_id)
                    row3.size = p3.stat().st_size
                    row3.next_seq = 2
                    updated_t3_size["val"] = row3.size
                    other.commit()
            segs = []
            for line in Path(audio_path).read_text(encoding="utf-8").splitlines():
                if line.count("|") == 2:
                    a, b, txt = line.split("|")
                    segs.append(Segment(float(a), float(b), txt))
            return TranscriptResult(
                text=" ".join(s.text for s in segs), segments=segs, duration_sec=9.0, processing_sec=0.1, model=self.name
            )

    def spy_mix(sources, dest: Path):
        mixed_sources.extend(src for src, _ in sources)
        return False, 0.0

    monkeypatch.setattr(online_jobs, "get_stt_provider", lambda: MidJobSTT())
    monkeypatch.setattr(online_jobs.audio_mix, "segments_rms", lambda path, intervals: [0.2] * len(intervals))
    monkeypatch.setattr(online_jobs.audio_mix, "mix_files", spy_mix)

    res = online_jobs.process_online_meeting_job(mid)
    assert res["tracks"] == 2 and res["errors"] == []

    # Mid-job T2 MUST NOT be mixed or marked merged=True!
    assert p2 not in mixed_sources
    assert set(mixed_sources) == {p1, p3}

    with SessionLocal() as db:
        row1 = db.get(MeetingTrack, t1_id)
        row2 = db.get(MeetingTrack, t2_id)
        row3 = db.get(MeetingTrack, t3_id)
        assert row1.merged is True
        assert row2.merged is False and row2.segments == [] and row2.transcribed_size == 0 and row2.has_new_audio is True
        assert row3.merged is True and row3.transcribed_size == updated_t3_size["val"] and not row3.has_new_audio

    # Part 2: When ALL initially-attempted tracks error while a mid-job track arrives,
    # len(errors) == len(attempted_ids) MUST still report the STT error (not "Không nhận ra lời nói")!
    with SessionLocal() as db:
        m2 = Meeting(
            workspace_id=ws["id"],
            title="Họp L3 Error",
            meeting_date=date(2026, 11, 16),
            source_type="online",
            status=MeetingStatus.QUEUED,
            progress=0,
            created_by=nam["_user"]["id"],
        )
        db.add(m2)
        db.flush()
        room2 = MeetingRoom(
            workspace_id=ws["id"],
            code=f"room-l3-err-{m2.id}",
            title=m2.title,
            host_id=nam["_user"]["id"],
            status=RoomStatus.ENDED,
            recording_started_at=now,
            recording_stopped_at=now,
            ended_at=now,
            meeting_id=m2.id,
            finalized=True,
        )
        db.add(room2)
        db.flush()
        rdir2 = svc.upload_root() / "rooms" / str(room2.id)
        rdir2.mkdir(parents=True, exist_ok=True)
        e1 = rdir2 / "e1.webm"
        e2 = rdir2 / "e2.webm"
        e1.write_bytes(b"0|2|Corrupt track.\n")
        e2.write_bytes(b"")
        te1 = MeetingTrack(
            room_id=room2.id, meeting_id=m2.id, user_id=nam["_user"]["id"], speaker_name="Nam",
            started_at=now, audio_path=str(e1.relative_to(svc.upload_root())), audio_mime="audio/webm",
            size=e1.stat().st_size, next_seq=1, finished=True,
        )
        te2 = MeetingTrack(
            room_id=room2.id, meeting_id=m2.id, user_id=lan["_user"]["id"], speaker_name="Lan",
            started_at=now, audio_path=str(e2.relative_to(svc.upload_root())), audio_mime="audio/webm",
            size=0, next_seq=0, finished=False,
        )
        db.add_all([te1, te2])
        db.commit()
        mid_err, te2_id = m2.id, te2.id

    class FailingMidJobSTT:
        name = "fake-whisper"

        def transcribe(self, audio_path, language="vi", on_progress=None, initial_prompt=None):
            with SessionLocal() as other:
                e2.write_bytes(b"1|2|Late chunk.\n")
                r = other.get(MeetingTrack, te2_id)
                r.size = e2.stat().st_size
                other.commit()
            raise RuntimeError("Whisper GPU crash")

    monkeypatch.setattr(online_jobs, "get_stt_provider", lambda: FailingMidJobSTT())
    err_res = online_jobs.process_online_meeting_job(mid_err)
    assert "Whisper GPU crash" in err_res.get("error", "")
    with SessionLocal() as db:
        assert db.get(MeetingTrack, te2_id).merged is False


# =============================================================================
# L4 — update_draft locks ExtractedTask & prevents reverting ACCEPTED -> PENDING
# =============================================================================


def test_l4_update_draft_uses_for_update_lock_and_cannot_revert_accepted_draft(client, monkeypatch):
    owner = register(client, "owner_l4@example.com", "Nguyễn Văn Nam")
    ws = client.post("/api/workspaces", json={"name": "Nhóm L4"}, headers=auth(owner)).json()
    board_id = ws["boards"][0]["id"]
    mid = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp L4", "meeting_date": "2026-11-16", "text": TRANSCRIPT},
        headers=auth(owner),
    ).json()["id"]
    _run_job(monkeypatch, mid, FakeLLM())

    drafts = client.get(f"/api/meetings/{mid}", headers=auth(owner)).json()["extracted_tasks"]
    draft_id = drafts[0]["id"]

    # 1. Verify update_draft emits FOR UPDATE OF meetings & FOR UPDATE OF extracted_tasks
    lock_sqls: list[str] = []

    def _capture_sql(conn, cursor, statement, parameters, context, executemany):
        low = statement.lower()
        if "for update" in low:
            lock_sqls.append(low)

    event.listen(engine, "before_cursor_execute", _capture_sql)
    try:
        r_patch = client.patch(f"/api/extracted-tasks/{draft_id}", json={"title": "Viết chương 2 (v2)"}, headers=auth(owner))
    finally:
        event.remove(engine, "before_cursor_execute", _capture_sql)

    assert r_patch.status_code == 200
    assert any("for update of meetings" in s for s in lock_sqls), lock_sqls
    assert any("for update of extracted_tasks" in s for s in lock_sqls), lock_sqls

    # 2. Deterministic interleaving: thread 1 holds Meeting lock and transitions draft -> ACCEPTED;
    # concurrent update_draft(selected=True) waits on lock, reloads ACCEPTED, returns 409 (NEVER reverts to PENDING!)
    lock_acquired = threading.Event()

    def push_while_holding_lock():
        with SessionLocal() as db:
            m = db.scalar(select(Meeting).where(Meeting.id == mid).with_for_update(of=Meeting))
            d = db.scalar(select(ExtractedTask).where(ExtractedTask.id == draft_id).with_for_update(of=ExtractedTask))
            lock_acquired.set()
            time.sleep(0.15)
            d.status = ExtractedTaskStatus.ACCEPTED
            m.status = MeetingStatus.DONE
            db.commit()

    def concurrent_update():
        assert lock_acquired.wait(timeout=5)
        return client.patch(
            f"/api/extracted-tasks/{draft_id}",
            json={"selected": True, "title": "Should be rejected"},
            headers=auth(owner),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_push = pool.submit(push_while_holding_lock)
        f_upd = pool.submit(concurrent_update)
        f_push.result(timeout=10)
        r_upd = f_upd.result(timeout=10)

    assert r_upd.status_code == 409
    with SessionLocal() as db:
        d = db.get(ExtractedTask, draft_id)
        assert d.status == ExtractedTaskStatus.ACCEPTED
        assert d.title == "Viết chương 2 (v2)"

    # 3. Also test real concurrent HTTP PATCH (on REJECTED draft) vs POST /push
    mid2 = client.post(
        f"/api/workspaces/{ws['id']}/meetings",
        data={"title": "Họp L4 Race", "meeting_date": "2026-11-16", "text": TRANSCRIPT},
        headers=auth(owner),
    ).json()["id"]
    _run_job(monkeypatch, mid2, FakeLLM())
    d2_list = client.get(f"/api/meetings/{mid2}", headers=auth(owner)).json()["extracted_tasks"]
    target_id = d2_list[0]["id"]

    barrier = threading.Barrier(2)

    def do_push_http():
        barrier.wait(timeout=5)
        return client.post(f"/api/meetings/{mid2}/push", json={"board_id": board_id}, headers=auth(owner))

    def do_patch_http():
        barrier.wait(timeout=5)
        return client.patch(f"/api/extracted-tasks/{target_id}", json={"selected": True, "title": "Race Edit"}, headers=auth(owner))

    with ThreadPoolExecutor(max_workers=2) as pool:
        fp = pool.submit(do_push_http)
        fu = pool.submit(do_patch_http)
        rp, ru = fp.result(timeout=10), fu.result(timeout=10)

    assert rp.status_code == 200
    assert ru.status_code in (200, 409)
    with SessionLocal() as db:
        row = db.get(ExtractedTask, target_id)
        # Draft MUST stay ACCEPTED with valid task_id (never reverted to PENDING!)
        assert row.status == ExtractedTaskStatus.ACCEPTED
        assert row.task_id is not None
