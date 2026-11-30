"""Unit & integration tests for High-severity backend AI & worker bug fixes (#12, #13, #14, #15, #20)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from app.ai.extraction import extract_meeting
from app.ai.postprocess.name_matching import MemberInfo
from app.ai.stt.base import Segment, TranscriptResult
from app.ai.stt.faster_whisper_provider import FasterWhisperProvider, is_prompt_echo
from app.core.database import SessionLocal
from app.models import Meeting, MeetingRoom, MeetingStatus, MeetingTrack, RoomStatus, Transcript
from app.services import meeting_service, room_service
from app.workers import jobs, online_jobs
from tests.conftest import auth, register

NEUTRAL_PROMPT = jobs.NEUTRAL_VI_INITIAL_PROMPT
HOTWORDS = "Nguyễn Văn Nam, anh Nam, Lê Quang Minh, Trần Thị Lan"


# =============================================================================
# Bug #12 — faster_whisper_provider.py: is_prompt_echo false positives & retry
# =============================================================================


@pytest.mark.parametrize(
    "utterance",
    [
        "Đầy đủ.",
        "Nhóm mình.",
        "Bản ghi đâu?",
        "Anh Nam.",
        "Chị Lan.",
        "Nam.",
        "Tiếng Việt.",
        "Trao đổi nhóm.",
        "Dấu câu.",
        "Mạnh phụ trách phần backend.",
        "Nam làm phần cơ sở dữ liệu.",
        "Nguyễn Văn Nam làm phần kiểm thử nhé.",
    ],
)
def test_is_prompt_echo_does_not_flag_normal_vietnamese_speech(utterance: str):
    assert not is_prompt_echo(utterance, NEUTRAL_PROMPT, HOTWORDS), utterance


@pytest.mark.parametrize(
    "echo",
    [
        NEUTRAL_PROMPT,
        "Bản ghi cuộc trò chuyện, trao đổi nhóm bằng tiếng Việt.",
        "Bản ghi cuộc trò chuyện.",
        "đầy đủ dấu câu.",
        "Nguyễn Văn Nam.",
        "Trần Thị Lan",
        "Nguyễn Văn Nam, Trần Thị Lan.",
        "Nguyễn Văn Nam, anh Nam, Lê Quang Minh, Trần Thị Lan",
    ],
)
def test_is_prompt_echo_catches_genuine_prompt_and_hotword_echoes(echo: str):
    assert is_prompt_echo(echo, NEUTRAL_PROMPT, HOTWORDS), echo


def test_faster_whisper_transcribe_does_not_rerun_on_normal_short_utterances_or_single_name():
    """A normal meeting containing 'Đầy đủ.', 'Nhóm mình.', 'Bản ghi đâu?', 'Anh Nam.' (and even 1
    single full-name callout among 10 segments) must NOT trigger a 2nd Whisper pass."""
    calls: list[tuple[str | None, str | None]] = []

    class FakeModel:
        def transcribe(self, audio_input, **kwargs):
            calls.append((kwargs.get("initial_prompt"), kwargs.get("hotwords")))
            segs = [
                NS(start=0.0, end=2.0, text="Chào mọi người, mình điểm danh nhé.", no_speech_prob=0.05, avg_logprob=-0.2, words=None),
                NS(start=2.0, end=3.0, text="Đầy đủ.", no_speech_prob=0.05, avg_logprob=-0.2, words=None),
                NS(start=3.0, end=4.0, text="Nhóm mình.", no_speech_prob=0.05, avg_logprob=-0.2, words=None),
                NS(start=4.0, end=5.0, text="Bản ghi đâu?", no_speech_prob=0.05, avg_logprob=-0.2, words=None),
                NS(start=5.0, end=6.0, text="Anh Nam.", no_speech_prob=0.05, avg_logprob=-0.2, words=None),
                NS(start=6.0, end=7.0, text="Nguyễn Văn Nam.", no_speech_prob=0.05, avg_logprob=-0.2, words=None),
                NS(start=7.0, end=10.0, text="Tuần này Lan làm phần báo cáo chương ba.", no_speech_prob=0.05, avg_logprob=-0.2, words=None),
                NS(start=10.0, end=13.0, text="Minh phụ trách phần triển khai giao diện.", no_speech_prob=0.05, avg_logprob=-0.2, words=None),
                NS(start=13.0, end=16.0, text="Hạn chót là thứ Sáu tuần này nhé.", no_speech_prob=0.05, avg_logprob=-0.2, words=None),
                NS(start=16.0, end=19.0, text="Cảm ơn mọi người đã tham gia buổi họp.", no_speech_prob=0.05, avg_logprob=-0.2, words=None),
            ]
            return iter(segs), NS(language="vi", duration=19.0)

    provider = object.__new__(FasterWhisperProvider)
    provider.name = "faster-whisper/fake"
    provider.model = FakeModel()

    res = provider.transcribe("fake.wav", language="vi", initial_prompt=NEUTRAL_PROMPT, hotwords=HOTWORDS)
    assert len(calls) == 1
    assert calls[0] == (NEUTRAL_PROMPT, HOTWORDS)
    assert provider.prompt_echo is False
    assert len(res.segments) == 10


def test_faster_whisper_transcribe_reruns_without_hints_on_real_prompt_echo():
    """Short unclear clip where Whisper actually echoes the prompt/names -> retries once without hints."""
    calls: list[tuple[str | None, str | None]] = []

    class FakeModel:
        def transcribe(self, audio_input, **kwargs):
            prompt, hw = kwargs.get("initial_prompt"), kwargs.get("hotwords")
            calls.append((prompt, hw))
            if prompt or hw:
                segs = [
                    NS(start=0.0, end=3.0, text="Nguyễn Văn Nam.", no_speech_prob=0.1, avg_logprob=-0.3, words=None),
                ]
            else:
                segs = [
                    NS(start=0.0, end=3.0, text="Alo mọi người nghe rõ không?", no_speech_prob=0.1, avg_logprob=-0.2, words=None),
                ]
            return iter(segs), NS(language="vi", duration=3.0)

    provider = object.__new__(FasterWhisperProvider)
    provider.name = "faster-whisper/fake"
    provider.model = FakeModel()

    res = provider.transcribe("fake.wav", language="vi", initial_prompt=NEUTRAL_PROMPT, hotwords=HOTWORDS)
    assert calls == [(NEUTRAL_PROMPT, HOTWORDS), (None, None)]
    assert provider.prompt_echo is True
    assert provider.dropped == ["Nguyễn Văn Nam."]
    assert [s.text for s in res.segments] == ["Alo mọi người nghe rõ không?"]


# =============================================================================
# Bug #20 (extraction part) — extraction.py ignores removed workspace members
# =============================================================================


class _FakeLLM:
    name = "fake-llm"
    max_input_chars = 100_000

    def __init__(self, answer: dict):
        self.answer = answer
        self.last_usage = {"input_tokens": 10, "output_tokens": 10}

    def generate_json(self, system_prompt, user_prompt, schema):
        return self.answer


def test_extraction_does_not_assign_removed_member_via_speaker_label():
    """User 2 spoke in the Online Meeting, then was removed from workspace before summarization.
    `_postprocess` must NOT assign `assignee_id=2` via `speakers[label]` or `said_by`."""
    # Only Nam (id=1) remains in workspace; Lan (id=2) was removed!
    remaining_members = [MemberInfo(1, "Nguyễn Văn Nam", ["Nam"])]
    segments = [
        {"start": 0.0, "end": 3.0, "text": "Để em làm phần thiết kế giao diện nhé.", "speaker": "Trần Thị Lan", "speaker_id": 2},
        {"start": 4.0, "end": 7.0, "text": "Anh sẽ làm phần backend nhé.", "speaker": "Nguyễn Văn Nam", "speaker_id": 1},
    ]
    answer = {
        "summary": {"topic": "Phân công", "key_points": [], "decisions": [], "open_issues": []},
        "action_items": [
            {
                "task": "Thiết kế giao diện",
                "assignees": ["Trần Thị Lan"],
                "due": "",
                "priority": "medium",
                "evidence": "Trần Thị Lan: Để em làm phần thiết kế giao diện nhé.",
            },
            {
                "task": "Làm phần backend",
                "assignees": ["Nguyễn Văn Nam"],
                "due": "",
                "priority": "medium",
                "evidence": "Nguyễn Văn Nam: Anh sẽ làm phần backend nhé.",
            },
        ],
    }

    res = extract_meeting(_FakeLLM(answer), segments, date(2026, 11, 16), remaining_members)
    lan_task, nam_task = res.items

    # Removed speaker Lan (id=2) must NOT be assigned assignee_id=2; falls back to text-name ("none")
    assert lan_task.assignee_id is None
    assert lan_task.assignee_match == "none"
    assert lan_task.raw_assignee == "Trần Thị Lan"
    # Prefix stripping still worked even for the removed speaker
    assert lan_task.evidence_quote == "Để em làm phần thiết kế giao diện nhé."
    assert lan_task.evidence_found is True

    # Active member Nam (id=1) still resolves normally
    assert (nam_task.assignee_id, nam_task.assignee_match) == (1, "speaker")


# =============================================================================
# Helpers for DB-backed worker tests (#13, #14, #15)
# =============================================================================


def _create_online_meeting_with_tracks(client, *, status: str = MeetingStatus.TRANSCRIBED):
    """Create workspace, meeting, room, transcript, and 2 tracks on disk for online_jobs tests."""
    nam = register(client, "nam_high@example.com", "Nguyễn Văn Nam")
    lan = register(client, "lan_high@example.com", "Trần Thị Lan")
    ws = client.post("/api/workspaces", json={"name": "Nhóm High"}, headers=auth(nam)).json()
    client.post("/api/workspaces/join", json={"invite_code": ws["invite_code"]}, headers=auth(lan))

    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        m = Meeting(
            workspace_id=ws["id"],
            title="Họp Online High Fixes",
            meeting_date=date(2026, 11, 16),
            source_type="online",
            status=status,
            progress=100 if status == MeetingStatus.TRANSCRIBED else 50,
            created_by=nam["_user"]["id"],
        )
        db.add(m)
        db.flush()

        room = MeetingRoom(
            workspace_id=ws["id"],
            code=f"room-{m.id}",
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

        root = meeting_service.upload_root() / "rooms" / str(room.id)
        root.mkdir(parents=True, exist_ok=True)
        p1 = root / "t1.webm"
        p2 = root / "t2.webm"
        p1.write_bytes(b"0|3|Nam noi cau dau tien.\n")
        p2.write_bytes(b"4|7|Lan gui am thanh den muon.\n")

        t1 = MeetingTrack(
            room_id=room.id,
            meeting_id=m.id,
            user_id=nam["_user"]["id"],
            speaker_name="Nguyễn Văn Nam",
            started_at=now,
            audio_path=str(p1.relative_to(meeting_service.upload_root())),
            audio_mime="audio/webm",
            size=p1.stat().st_size,
            next_seq=1,
            finished=True,
            segments=[{"start": 0.0, "end": 3.0, "text": "Nam noi cau dau tien.", "speaker_id": nam["_user"]["id"], "speaker": "Nguyễn Văn Nam", "track_id": 1, "rms": 0.2}],
            transcribed_size=p1.stat().st_size,
            merged=True,
        )
        t2 = MeetingTrack(
            room_id=room.id,
            meeting_id=m.id,
            user_id=lan["_user"]["id"],
            speaker_name="Trần Thị Lan",
            started_at=now,
            audio_path=str(p2.relative_to(meeting_service.upload_root())),
            audio_mime="audio/webm",
            size=p2.stat().st_size,
            next_seq=1,
            finished=True,
            segments=[],
            transcribed_size=0,
            merged=False,
        )
        db.add_all([t1, t2])
        db.flush()
        t1.segments[0]["track_id"] = t1.id

        tr = Transcript(
            meeting_id=m.id,
            segments=list(t1.segments),
            full_text="Nguyễn Văn Nam: Nam noi cau dau tien.",
            language="vi",
            stt_model="fake-whisper",
            duration_sec=3.0,
            processing_sec=0.2,
            edited=False,
        )
        db.add(tr)
        db.commit()
        return m.id, t1.id, t2.id, nam, lan


class _ScriptSTT:
    name = "fake-whisper"

    def __init__(self, on_call=None):
        self.on_call = on_call

    def transcribe(self, audio_path, language="vi", on_progress=None, initial_prompt=None):
        if self.on_call:
            self.on_call(audio_path, on_progress)
        segs = []
        with open(audio_path, encoding="utf-8") as f:
            for line in f.read().splitlines():
                if line.count("|") == 2:
                    a, b, text = line.split("|")
                    segs.append(Segment(float(a), float(b), text))
        if on_progress:
            on_progress(1.0)
        return TranscriptResult(
            text=" ".join(s.text for s in segs),
            segments=segs,
            language="vi",
            duration_sec=max((s.end for s in segs), default=0.0),
            processing_sec=0.1,
            model=self.name,
        )


# =============================================================================
# Bug #13 — process_late_track_job must NOT skip when meeting is SUMMARIZING
# =============================================================================


def test_late_track_transcribes_and_stays_pending_during_summarizing(client, monkeypatch):
    mid, _, t2_id, _, _ = _create_online_meeting_with_tracks(client, status=MeetingStatus.SUMMARIZING)

    monkeypatch.setattr(online_jobs, "get_stt_provider", lambda: _ScriptSTT())
    monkeypatch.setattr(online_jobs.audio_mix, "segments_rms", lambda path, intervals: [0.15] * len(intervals))
    monkeypatch.setattr(online_jobs.audio_mix, "mix_files", lambda sources, dest: (False, 0.0))

    res = online_jobs.process_late_track_job(t2_id)
    assert res == {"pending": True}

    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        t2 = db.get(MeetingTrack, t2_id)
        # Meeting status & transcript remain untouched while summarizing runs
        assert m.status == MeetingStatus.SUMMARIZING
        assert len(m.transcript.segments) == 1
        # Late track WAS transcribed and marked merged=False so UI shows "Bổ sung" button
        assert len(t2.segments) == 1
        assert t2.segments[0]["text"] == "Lan gui am thanh den muon."
        assert t2.transcribed_size == t2.size
        assert t2.merged is False

    # Still skips when meeting is QUEUED or TRANSCRIBING (main STT job will handle it)
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        m.status = MeetingStatus.TRANSCRIBING
        db.commit()
    assert online_jobs.process_late_track_job(t2_id) == {"skipped": "meeting is processing"}


# =============================================================================
# Bug #14 — Deleted meetings during worker execution (jobs.py & online_jobs.py)
# =============================================================================


def test_process_meeting_job_handles_meeting_deleted_mid_stt(client, monkeypatch):
    nam = register(client, "del_stt@example.com", "Nguyễn Văn Nam")
    ws = client.post("/api/workspaces", json={"name": "Nhóm Del"}, headers=auth(nam)).json()
    audio_dir = meeting_service.upload_root() / "meetings"
    audio_dir.mkdir(parents=True, exist_ok=True)
    audio_file = audio_dir / "del_test.wav"
    audio_file.write_bytes(b"RIFF" + b"\x00" * 100)

    with SessionLocal() as db:
        m = Meeting(
            workspace_id=ws["id"],
            title="Sắp bị xóa",
            meeting_date=date(2026, 11, 16),
            source_type="audio",
            audio_path=str(audio_file.relative_to(meeting_service.upload_root())),
            audio_filename="del_test.wav",
            audio_size=audio_file.stat().st_size,
            status=MeetingStatus.QUEUED,
            created_by=nam["_user"]["id"],
        )
        db.add(m)
        db.commit()
        mid = m.id

    class DeleteMidSTT:
        name = "fake-whisper"

        def transcribe(self, audio_path, language="vi", on_progress=None, initial_prompt=None):
            # Delete meeting from another DB session right before progress update & completion
            with SessionLocal() as other_db:
                target = other_db.get(Meeting, mid)
                other_db.delete(target)
                other_db.commit()
            if on_progress:
                on_progress(0.5)  # Must catch StaleDataError/ObjectDeletedError cleanly!
            segs = [Segment(0.0, 2.0, "Câu nói mẫu.")]
            return TranscriptResult(text="Câu nói mẫu.", segments=segs, duration_sec=2.0, processing_sec=0.1, model=self.name)

    monkeypatch.setattr(jobs, "get_stt_provider", lambda: DeleteMidSTT())
    monkeypatch.setattr(jobs, "fix_webm_duration", lambda p: False)

    res = jobs.process_meeting_job(mid)
    assert res == {"skipped": "deleted"}


def test_process_online_meeting_job_cleans_up_orphan_mix_when_deleted_during_write_mix(client, monkeypatch):
    mid, t1_id, t2_id, _, _ = _create_online_meeting_with_tracks(client, status=MeetingStatus.QUEUED)
    # Remove pre-existing transcript so process_online_meeting_job runs cleanly from QUEUED
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        ws_id = m.workspace_id
        if m.transcript:
            db.delete(m.transcript)
        db.commit()

    mixed_dest = meeting_service.upload_root() / "meetings" / str(ws_id) / f"{mid}.webm"

    def fake_mix_files(sources, dest: Path):
        dest.write_bytes(b"FAKE_WEBM_MIX_DATA")
        # Simulate user deleting the meeting while ffmpeg write_mix is running!
        with SessionLocal() as other_db:
            target = other_db.get(Meeting, mid)
            other_db.delete(target)
            other_db.commit()
        return True, 7.0

    monkeypatch.setattr(online_jobs, "get_stt_provider", lambda: _ScriptSTT())
    monkeypatch.setattr(online_jobs.audio_mix, "segments_rms", lambda path, intervals: [0.2] * len(intervals))
    monkeypatch.setattr(online_jobs.audio_mix, "mix_files", fake_mix_files)

    res = online_jobs.process_online_meeting_job(mid)
    assert res == {"skipped": "deleted"}
    # Orphan .webm written by write_mix MUST be deleted!
    assert not mixed_dest.exists()


def test_process_online_meeting_job_handles_deleted_meeting_during_progress_and_track_loop(client, monkeypatch):
    mid, _, _, _, _ = _create_online_meeting_with_tracks(client, status=MeetingStatus.QUEUED)
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        if m.transcript:
            db.delete(m.transcript)
        db.commit()

    def delete_on_first_track(audio_path, on_progress):
        with SessionLocal() as other_db:
            target = other_db.get(Meeting, mid)
            if target is not None:
                other_db.delete(target)
                other_db.commit()
        if on_progress:
            on_progress(0.5)

    monkeypatch.setattr(online_jobs, "get_stt_provider", lambda: _ScriptSTT(on_call=delete_on_first_track))
    monkeypatch.setattr(online_jobs.audio_mix, "segments_rms", lambda path, intervals: [0.2] * len(intervals))
    monkeypatch.setattr(online_jobs.audio_mix, "mix_files", lambda sources, dest: (False, 0.0))

    res = online_jobs.process_online_meeting_job(mid)
    assert res == {"skipped": "deleted"}


# =============================================================================
# Bug #15 (worker part) — process_late_track_job preserves concurrent edits
# =============================================================================


def test_late_track_auto_merge_aborts_to_pending_if_edited_during_transcribe_or_mix(client, monkeypatch):
    """If transcript was untouched when late-track job started, but a user manually edited/polished
    it while `write_mix` ran, auto-merge (force=False) must NOT overwrite those edits and must return
    `pending=True`."""
    mid, t1_id, t2_id, nam, _ = _create_online_meeting_with_tracks(client, status=MeetingStatus.TRANSCRIBED)

    def edit_during_mix(sources, dest: Path):
        # Concurrent manual edit lands while write_mix is running!
        with SessionLocal() as other_db:
            m_other = other_db.get(Meeting, mid)
            m_other.transcript.segments = [
                {
                    "start": 0.0,
                    "end": 3.0,
                    "text": "Nam nói câu đầu tiên (đã sửa tay song song).",
                    "speaker_id": nam["_user"]["id"],
                    "speaker": "Nguyễn Văn Nam",
                    "track_id": t1_id,
                    "rms": 0.2,
                }
            ]
            m_other.transcript.full_text = "Nguyễn Văn Nam: Nam nói câu đầu tiên (đã sửa tay song song)."
            m_other.transcript.edited = True
            other_db.commit()
        dest.write_bytes(b"MIXED")
        return True, 7.0

    monkeypatch.setattr(online_jobs, "get_stt_provider", lambda: _ScriptSTT())
    monkeypatch.setattr(online_jobs.audio_mix, "segments_rms", lambda path, intervals: [0.15] * len(intervals))
    monkeypatch.setattr(online_jobs.audio_mix, "mix_files", edit_during_mix)

    res = online_jobs.process_late_track_job(t2_id, force=False)
    assert res == {"pending": True}

    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        t2 = db.get(MeetingTrack, t2_id)
        # Concurrent manual edit MUST be 100% preserved!
        assert m.transcript.edited is True
        assert [s["text"] for s in m.transcript.segments] == ["Nam nói câu đầu tiên (đã sửa tay song song)."]
        assert t2.merged is False


def test_late_track_forced_merge_reloads_concurrent_edit_instead_of_overwriting(client, monkeypatch):
    """Even with force=True, if another user edited speaker 1's text while write_mix ran,
    locking & reloading fresh transcript preserves speaker 1's edit while adding speaker 2's late lines."""
    mid, t1_id, t2_id, nam, _ = _create_online_meeting_with_tracks(client, status=MeetingStatus.TRANSCRIBED)

    def edit_during_mix(sources, dest: Path):
        with SessionLocal() as other_db:
            m_other = other_db.get(Meeting, mid)
            m_other.transcript.segments = [
                {
                    "start": 0.0,
                    "end": 3.0,
                    "text": "Nam đã sửa chính tả bằng AI song song.",
                    "speaker_id": nam["_user"]["id"],
                    "speaker": "Nguyễn Văn Nam",
                    "track_id": t1_id,
                    "rms": 0.2,
                }
            ]
            m_other.transcript.edited = True
            other_db.commit()
        dest.write_bytes(b"MIXED")
        return True, 7.0

    monkeypatch.setattr(online_jobs, "get_stt_provider", lambda: _ScriptSTT())
    monkeypatch.setattr(online_jobs.audio_mix, "segments_rms", lambda path, intervals: [0.15] * len(intervals))
    monkeypatch.setattr(online_jobs.audio_mix, "mix_files", edit_during_mix)

    res = online_jobs.process_late_track_job(t2_id, force=True)
    assert res["merged"] is True

    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        t2 = db.get(MeetingTrack, t2_id)
        assert m.transcript.edited is True
        assert [s["text"] for s in m.transcript.segments] == [
            "Nam đã sửa chính tả bằng AI song song.",
            "Lan gui am thanh den muon.",
        ]
        assert t2.merged is True


def test_late_track_cleans_orphan_mix_when_meeting_deleted_during_write_mix(client, monkeypatch):
    mid, _, t2_id, _, _ = _create_online_meeting_with_tracks(client, status=MeetingStatus.TRANSCRIBED)
    with SessionLocal() as db:
        ws_id = db.get(Meeting, mid).workspace_id
    mixed_dest = meeting_service.upload_root() / "meetings" / str(ws_id) / f"{mid}.webm"

    def delete_during_mix(sources, dest: Path):
        dest.write_bytes(b"LATE_ORPHAN_MIX")
        with SessionLocal() as other_db:
            target = other_db.get(Meeting, mid)
            other_db.delete(target)
            other_db.commit()
        return True, 7.0

    monkeypatch.setattr(online_jobs, "get_stt_provider", lambda: _ScriptSTT())
    monkeypatch.setattr(online_jobs.audio_mix, "segments_rms", lambda path, intervals: [0.15] * len(intervals))
    monkeypatch.setattr(online_jobs.audio_mix, "mix_files", delete_during_mix)

    res = online_jobs.process_late_track_job(t2_id, force=True)
    assert res == {"skipped": "deleted"}
    assert not mixed_dest.exists()
