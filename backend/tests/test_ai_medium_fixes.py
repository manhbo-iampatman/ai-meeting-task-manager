"""Unit tests for Medium backend AI & audio postprocess logic bug fixes (#24, #26, #27, #32)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from app.ai.audio_preprocess import (
    _boost_muffled_highs,
    _compute_frame_rms,
    _noise_gate_and_agc,
    preprocess_audio_for_stt,
)
from app.ai.extraction import extract_meeting, speaker_labels
from app.ai.postprocess import speaker_merge
from app.ai.postprocess.name_matching import MemberInfo
from app.ai.postprocess.vi_date_parser import parse_due
from app.core.database import SessionLocal
from app.models import Meeting, MeetingStatus
from app.workers import online_jobs
from tests.conftest import auth, register

BASE_DATE = date(2026, 11, 16)  # Thứ Hai 16/11/2026


# =============================================================================
# Bug #24 — vi_date_parser.py (6 Vietnamese date parsing edge cases)
# =============================================================================


@pytest.mark.parametrize(
    ("text", "expected", "expected_approx"),
    [
        # 24.1: Duration ranges must NOT be misparsed as DD-MM (e.g. 2027-03-02)
        ("2-3 ngày nữa", date(2026, 11, 19), True),
        ("1-2 tuần nữa", date(2026, 11, 30), True),
        ("trong 2-3 ngày", date(2026, 11, 19), True),
        ("sau 1-2 tuần", date(2026, 11, 30), True),
        ("1-2 tháng nữa", date(2027, 1, 16), True),
        ("2–3 hôm nữa", date(2026, 11, 19), True),
        # 24.2: ISO dates YYYY-MM-DD / YYYY/MM/DD / YYYY.MM.DD
        ("2026-11-05", date(2026, 11, 5), False),
        ("2026/11/05", date(2026, 11, 5), False),
        ("2026.11.05", date(2026, 11, 5), False),
        ("hạn 2026-11-05.", date(2026, 11, 5), False),
        ("2027-01-15", date(2027, 1, 15), False),
        # 24.3: Trailing periods on Vietnamese word numbers
        ("ngày hai mươi lăm.", date(2026, 11, 25), False),
        ("ngày 15 tháng mười một.", date(2026, 11, 15), True),  # 1 ngày trước 16/11 → đánh dấu đã qua
        ("ngày mười lăm tháng mười hai.", date(2026, 12, 15), False),
        ("ngày hai mươi lăm tháng mười một.", date(2026, 11, 25), False),
        # 24.4: Spoken Vietnamese shorthand without "mươi"
        ("ngày hai mốt", date(2026, 11, 21), False),
        ("ngày hai mốt.", date(2026, 11, 21), False),
        ("ngày hai lăm", date(2026, 11, 25), False),
        ("ngày hai nhăm", date(2026, 11, 25), False),
        ("ngày hai tư", date(2026, 11, 24), False),
        ("hai tư tháng 11", date(2026, 11, 24), False),
        ("hai mốt tháng mười hai", date(2026, 12, 21), False),
        ("ngày hai tám", date(2026, 11, 28), False),
        ("ngày ba mốt tháng mười hai", date(2026, 12, 31), False),
        # Make sure "ngày mốt" / "ngày hai mươi mốt" still work!
        ("ngày mốt", date(2026, 11, 18), False),
        ("ngày hai mươi mốt", date(2026, 11, 21), False),
        # 24.5: Year qualifiers @ynext and @yYYYY in _vague
        ("cuối tháng 11 năm sau", date(2027, 11, 30), True),
        ("cuối tháng 11 năm 2027", date(2027, 11, 30), True),
        ("đầu tháng 11 năm sau", date(2027, 11, 1), True),
        ("giữa tháng 11 năm 2027", date(2027, 11, 15), True),
        ("cuối tháng 2 năm 2028", date(2028, 2, 29), True),
        ("cuối năm 2027", date(2027, 12, 31), True),
        ("cuối năm sau", date(2027, 12, 31), True),
        ("đầu năm sau", date(2027, 1, 1), True),
        ("25/11 năm 2027", date(2027, 11, 25), False),
        # 24.6: Dot-formatted clock times must NOT be misparsed as DD.MM
        ("trước 9.10 sáng mai", date(2026, 11, 17), False),
        ("trước 9.10 sáng mai.", date(2026, 11, 17), False),
        ("lúc 8.05 tối nay", date(2026, 11, 16), False),
        ("14.05 chiều mai", date(2026, 11, 17), False),
        ("9.10 sáng thứ Sáu tuần này", date(2026, 11, 20), False),
        ("9.10h sáng mai", date(2026, 11, 17), False),
        ("9.10 sáng 25/11", date(2026, 11, 25), False),
        # Real dot-formatted dates must STILL parse as dates
        ("25.11.2026", date(2026, 11, 25), False),
        ("25.11", date(2026, 11, 25), False),
        ("ngày 9.10", date(2026, 10, 9), True),
    ],
)
def test_vi_date_parser_medium_fixes(text: str, expected: date, expected_approx: bool):
    r = parse_due(text, BASE_DATE)
    assert r.date == expected, f"{text!r} -> got {r}, expected {expected}"
    assert r.approximate is expected_approx, f"{text!r} -> got {r}"


def test_vi_date_parser_invalid_iso_and_clock_only_do_not_misparse():
    assert parse_due("2026-02-31", BASE_DATE).date is None
    assert parse_due("2026-13-05", BASE_DATE).date is None
    assert parse_due("trước 9.10 sáng", BASE_DATE).date is None


# =============================================================================
# Bug #26 — extraction.py duplicate speaker names
# =============================================================================


class _FakeLLM:
    name = "fake-llm"
    max_input_chars = 100_000

    def __init__(self, answer: dict):
        self.answer = answer
        self.last_usage = {"input_tokens": 10, "output_tokens": 10}

    def generate_json(self, system_prompt, user_prompt, schema):
        return self.answer


def test_speaker_labels_marks_duplicate_names_ambiguous_instead_of_overwriting():
    segments = [
        {"start": 0.0, "end": 3.0, "text": "Để em làm phần báo cáo nhé.", "speaker": "Nguyễn Văn Nam", "speaker_id": 1},
        {"start": 4.0, "end": 7.0, "text": "Để em làm phần backend nhé.", "speaker": "Nguyễn Văn Nam", "speaker_id": 2},
        {"start": 8.0, "end": 10.0, "text": "Cảm ơn hai bạn nhé.", "speaker": "Trần Thị Lan", "speaker_id": 3},
        {"start": 11.0, "end": 13.0, "text": "Dạ vâng ạ.", "speaker": "Nguyễn Văn Nam", "speaker_id": 1},
    ]
    labels = speaker_labels(segments)
    # Colliding normalized name must NOT resolve to speaker 2 (nor flip back to 1 on later segment)
    assert labels.get("nguyễn văn nam") is None
    # Unique speaker label still resolves normally
    assert labels["trần thị lan"] == 3


def test_duplicate_speaker_names_use_said_by_for_self_claim_and_ambiguous_for_other():
    members = [
        MemberInfo(1, "Nguyễn Văn Nam"),
        MemberInfo(2, "Nguyễn Văn Nam"),
        MemberInfo(3, "Trần Thị Lan"),
    ]
    segments = [
        {"start": 0.0, "end": 3.0, "text": "Để em làm phần báo cáo tiến độ nhé.", "speaker": "Nguyễn Văn Nam", "speaker_id": 1},
        {"start": 4.0, "end": 7.0, "text": "Còn phần backend để em phụ trách nhé.", "speaker": "Nguyễn Văn Nam", "speaker_id": 2},
        {"start": 8.0, "end": 11.0, "text": "Phần kiểm thử giao Nguyễn Văn Nam làm nhé.", "speaker": "Trần Thị Lan", "speaker_id": 3},
    ]
    answer = {
        "summary": {"topic": "Phân công", "key_points": [], "decisions": [], "open_issues": []},
        "action_items": [
            {
                "task": "Làm báo cáo tiến độ",
                "assignees": ["Nguyễn Văn Nam"],
                "due": "",
                "priority": "medium",
                "evidence": "Nguyễn Văn Nam: Để em làm phần báo cáo tiến độ nhé.",
            },
            {
                "task": "Phụ trách backend",
                "assignees": ["Nguyễn Văn Nam"],
                "due": "",
                "priority": "medium",
                "evidence": "Nguyễn Văn Nam: Còn phần backend để em phụ trách nhé.",
            },
            {
                "task": "Làm phần kiểm thử",
                "assignees": ["Nguyễn Văn Nam"],
                "due": "",
                "priority": "medium",
                "evidence": "Phần kiểm thử giao Nguyễn Văn Nam làm nhé.",
            },
        ],
    }
    res = extract_meeting(_FakeLLM(answer), segments, BASE_DATE, members)
    report, backend, qa = res.items

    # Self-claimed by Nam #1 -> resolved via said_by to speaker_id=1 (NOT overwritten to 2!)
    assert (report.assignee_id, report.assignee_match) == (1, "speaker")
    assert report.evidence_quote == "Để em làm phần báo cáo tiến độ nhé."
    assert report.evidence_found is True

    # Self-claimed by Nam #2 -> resolved via said_by to speaker_id=2
    assert (backend.assignee_id, backend.assignee_match) == (2, "speaker")

    # Assigned by Lan to "Nguyễn Văn Nam" -> ambiguous between [1, 2], NOT assigned to speaker 2
    assert qa.assignee_id is None
    assert qa.assignee_match == "ambiguous"
    assert sorted(qa.assignee_candidates) == [1, 2]


def test_only_duplicate_speakers_in_meeting_still_enables_said_by():
    """Even when EVERY speaker in the meeting shares the same name, said_by & prefix stripping must work."""
    members = [MemberInfo(10, "Nguyễn Văn Nam"), MemberInfo(20, "Nguyễn Văn Nam")]
    segments = [
        {"start": 0.0, "end": 3.0, "text": "Để mình chuẩn bị slide báo cáo nhé.", "speaker": "Nguyễn Văn Nam", "speaker_id": 10},
        {"start": 4.0, "end": 7.0, "text": "Mình sẽ quay video demo sản phẩm.", "speaker": "Nguyễn Văn Nam", "speaker_id": 20},
    ]
    answer = {
        "summary": {"topic": "Họp 2 người trùng tên", "key_points": [], "decisions": [], "open_issues": []},
        "action_items": [
            {
                "task": "Chuẩn bị slide báo cáo",
                "assignees": ["Nguyễn Văn Nam"],
                "due": "",
                "priority": "medium",
                "evidence": "Nguyễn Văn Nam: Để mình chuẩn bị slide báo cáo nhé.",
            },
            {
                "task": "Quay video demo sản phẩm",
                "assignees": ["Nguyễn Văn Nam"],
                "due": "",
                "priority": "medium",
                "evidence": "Nguyễn Văn Nam: Mình sẽ quay video demo sản phẩm.",
            },
        ],
    }
    res = extract_meeting(_FakeLLM(answer), segments, BASE_DATE, members)
    assert [(it.assignee_id, it.assignee_match) for it in res.items] == [(10, "speaker"), (20, "speaker")]


# =============================================================================
# Bug #27 — speaker_merge.py & online_jobs.save_transcript None-safety
# =============================================================================


def test_speaker_merge_handles_null_timestamps_safely():
    existing = [
        {"start": 0.0, "end": 3.0, "text": "Câu đầu có đủ mốc thời gian.", "speaker_id": 1, "speaker": "Nam", "track_id": 1, "rms": 0.2},
        {"start": None, "end": None, "text": "Ghi chú thêm bằng tay không có mốc giờ.", "speaker_id": 1, "speaker": "Nam", "track_id": 1},
        {"start": 5.0, "end": None, "text": "Câu chỉ có mốc bắt đầu không có mốc kết thúc.", "speaker_id": 1, "speaker": "Nam", "track_id": 1},
        {"start": None, "end": 12.0, "text": "Câu thiếu start nhưng có end.", "speaker_id": 1, "speaker": "Nam", "track_id": 1},
    ]
    late_track = [
        {"start": 0.4, "end": 3.1, "text": "Câu đầu có đủ mốc thời gian.", "speaker_id": 2, "speaker": "Lan", "track_id": 2, "rms": 0.02},
        {"start": 6.0, "end": 9.5, "text": "Phần ghi âm đến muộn của Lan.", "speaker_id": 2, "speaker": "Lan", "track_id": 2, "rms": 0.18},
    ]

    merged, echoes = speaker_merge.replace_track(existing, track_id=2, new=late_track)
    # Echo from Lan at t=0.4s is still filtered out properly
    assert len(echoes) == 1 and echoes[0]["track_id"] == 2
    texts = [s["text"] for s in merged]
    assert "Câu đầu có đủ mốc thời gian." in texts
    assert "Phần ghi âm đến muộn của Lan." in texts
    assert "Ghi chú thêm bằng tay không có mốc giờ." in texts
    assert "Câu chỉ có mốc bắt đầu không có mốc kết thúc." in texts
    assert "Câu thiếu start nhưng có end." in texts
    # Timestamped segments remain sorted first, null-start segments placed at the end
    starts = [s["start"] for s in merged]
    assert starts[:3] == [0.0, 5.0, 6.0]
    assert starts[3:] == [None, None]

    # merge_tracks / drop_echoes also handle all-None timestamps without raising TypeError
    all_null = [
        {"start": None, "end": None, "text": "Dòng tự thêm một không có mốc giờ.", "speaker_id": 1, "track_id": 1},
        {"start": None, "end": None, "text": "Dòng tự thêm một không có mốc giờ.", "speaker_id": 2, "track_id": 2},
    ]
    kept, dropped = speaker_merge.drop_echoes(all_null)
    assert len(kept) == 2 and dropped == []


def test_online_jobs_save_transcript_handles_null_end_timestamps(client):
    user = register(client, "nullts@example.com", "Nguyễn Văn Nam")
    ws = client.post("/api/workspaces", json={"name": "Nhóm NullTS"}, headers=auth(user)).json()

    with SessionLocal() as db:
        m = Meeting(
            workspace_id=ws["id"],
            title="Online edited null timestamps",
            meeting_date="2026-11-16",
            source_type="online",
            status=MeetingStatus.TRANSCRIBED,
            progress=100,
            created_by=user["_user"]["id"],
        )
        db.add(m)
        db.flush()

        segs = [
            {"start": 0.0, "end": 4.5, "text": "Câu bình thường.", "speaker": "Nguyễn Văn Nam", "speaker_id": 1},
            {"start": None, "end": None, "text": "Dòng sửa tay không có mốc giờ.", "speaker": "Nguyễn Văn Nam", "speaker_id": 1},
            {"start": 6.0, "end": None, "text": "Dòng thiếu end.", "speaker": "Nguyễn Văn Nam", "speaker_id": 1},
        ]
        tr = online_jobs.save_transcript(db, m, segs, "fake-whisper", duration=2.0, took=0.5)
        db.commit()
        assert tr.duration_sec == 4.5

        # Refresh relationship so save_transcript updates the existing transcript row
        db.refresh(m)
        # All segments having end=None should fall back cleanly to duration (or 0.0)
        segs_all_none = [{"start": None, "end": None, "text": "Chỉ có chữ.", "speaker": "Nguyễn Văn Nam"}]
        tr2 = online_jobs.save_transcript(db, m, segs_all_none, "fake-whisper", duration=0.0, took=0.2)
        db.commit()
        assert tr2.duration_sec == 0.0


# =============================================================================
# Bug #32 — audio_preprocess.py sparse speaker (< 5% talk time) AGC & high boost
# =============================================================================


def test_audio_preprocess_boosts_sparse_quiet_speaker_under_5_percent():
    """Speaker talks for only ~2.5% of the recording (global p95 is silent) -> AGC must still boost speech
    while keeping the 97.5% silent portion quiet."""
    sr = 16000
    total_sec = 20.0  # 20s total, 0.5s speech = 2.5% (< 5%, so global p95 is pure silence)
    n_total = int(sr * total_sec)
    n_speech = int(sr * 0.5)

    rng = np.random.default_rng(42)
    sig = rng.normal(0.0, 0.0002, size=n_total).astype(np.float32)

    t_sp = np.arange(n_speech, dtype=np.float64) / sr
    # Quiet voice (~0.015 amplitude => ~0.0106 RMS) in the middle
    start = int(sr * 10.0)
    sig[start : start + n_speech] += (0.015 * np.sin(2 * np.pi * 400.0 * t_sp)).astype(np.float32)

    # Confirm the bug precondition: global p95 is way below 0.0015
    raw_rms = _compute_frame_rms(sig, int(0.02 * sr))
    assert float(np.percentile(raw_rms, 95)) < 0.0015

    leveled, _, speech_rms_after = _noise_gate_and_agc(sig, sample_rate=sr)
    speech_slice = leveled[start + 640 : start + n_speech - 640]
    silent_slice = leveled[: int(sr * 5.0)]

    speech_out_rms = float(np.sqrt(np.mean(speech_slice.astype(np.float64) ** 2)))
    silent_out_rms = float(np.sqrt(np.mean(silent_slice.astype(np.float64) ** 2)))

    # Quiet sparse speech is amplified close to target ~0.18, NOT skipped
    assert speech_out_rms > 0.12
    assert speech_rms_after > 0.12
    # Silent 97.5% stays muted/attenuated (not amplified!)
    assert silent_out_rms < 0.0003
    assert float(np.max(np.abs(leveled))) <= 0.9801


def test_audio_preprocess_boosts_muffled_highs_for_sparse_speaker():
    """Muffled speaker talking for ~2.5% of the call must still receive the +5.5 dB high-shelf boost."""
    sr = 16000
    n_total = int(sr * 20.0)
    n_speech = int(sr * 0.5)  # 2.5% of track -> global p95 is silent
    sig = np.zeros(n_total, dtype=np.float32)

    t_sp = np.arange(n_speech, dtype=np.float64) / sr
    start = int(sr * 8.0)
    # Muffled voice: dominant 400 Hz fundamental + very weak 2500 Hz consonant energy (< 3% energy > 1.5 kHz)
    voice = 0.22 * np.sin(2 * np.pi * 400.0 * t_sp) + 0.015 * np.sin(2 * np.pi * 2500.0 * t_sp)
    sig[start : start + n_speech] = voice.astype(np.float32)

    def _band_power(x: np.ndarray, lo: float, hi: float) -> float:
        spec = np.fft.rfft(x.astype(np.float64))
        freqs = np.fft.rfftfreq(x.size, d=1.0 / sr)
        mask = (freqs >= lo) & (freqs <= hi)
        return float(np.sum(spec.real[mask] ** 2 + spec.imag[mask] ** 2))

    # Test _boost_muffled_highs directly even when caller passes global p95_rms=0.0
    boosted_direct = _boost_muffled_highs(sig, p95_rms=0.0, sample_rate=sr)
    hf_before = _band_power(sig[start : start + n_speech], 2000.0, 3000.0)
    hf_after_direct = _band_power(boosted_direct[start : start + n_speech], 2000.0, 3000.0)
    assert hf_after_direct > hf_before * 2.5  # +5.5 dB ≈ 3.55x power

    # Test full pipeline preprocess_audio_for_stt on sparse quiet muffled speech
    quiet_muffled = (sig * 0.1).astype(np.float32)
    out = preprocess_audio_for_stt(quiet_muffled, sample_rate=sr)
    out_sp = out[start + 640 : start + n_speech - 640]
    hf_ratio_in = _band_power(quiet_muffled[start + 640 : start + n_speech - 640], 2000.0, 3000.0) / _band_power(
        quiet_muffled[start + 640 : start + n_speech - 640], 200.0, 600.0
    )
    hf_ratio_out = _band_power(out_sp, 2000.0, 3000.0) / _band_power(out_sp, 200.0, 600.0)
    assert float(np.sqrt(np.mean(out_sp.astype(np.float64) ** 2))) > 0.12
    assert hf_ratio_out > hf_ratio_in * 2.2


def test_audio_preprocess_still_skips_truly_silent_and_single_click_tracks():
    sr = 16000
    rng = np.random.default_rng(7)

    # Pure low-level Gaussian mic hiss (RMS ~ 0.0004)
    hiss = rng.normal(0.0, 0.0004, size=sr * 5).astype(np.float32)
    out_hiss = preprocess_audio_for_stt(hiss, sample_rate=sr)
    assert float(np.sqrt(np.mean(out_hiss.astype(np.float64) ** 2))) < 0.001

    # Muted track with a single stray 20ms mic-toggle click must NOT amplify the track
    with_click = rng.normal(0.0, 0.0002, size=sr * 10).astype(np.float32)
    with_click[sr * 5 : sr * 5 + 320] = 0.03
    leveled, _, speech_rms = _noise_gate_and_agc(with_click, sample_rate=sr)
    assert speech_rms == 0.0
    assert float(np.sqrt(np.mean(leveled[: sr * 4].astype(np.float64) ** 2))) < 0.0005
