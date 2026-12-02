"""Các job chạy trong worker (tiến trình riêng, có GPU).

Worker lấy job từ hàng đợi Redis `meetings` và gọi hàm tương ứng ở đây.
"""

import inspect
import logging
import re
import time
import unicodedata

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError

import app.ai.stt as stt_module
from app.ai.extraction import extract_meeting, same_task
from app.ai.llm import LLMError, get_llm_provider
from app.ai.postprocess.name_matching import HONORIFICS, MemberInfo, name_key
from app.ai.stt import get_stt_provider
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models import (
    ExtractedTask,
    ExtractedTaskStatus,
    Meeting,
    MeetingStatus,
    MeetingSummary,
    Transcript,
    WorkspaceMember,
)
from app.services.meeting_service import audio_abspath, fix_webm_duration, notify_meeting

log = logging.getLogger(__name__)

NEUTRAL_VI_INITIAL_PROMPT = "Bản ghi cuộc trò chuyện, trao đổi nhóm bằng tiếng Việt, đầy đủ dấu câu."
MAX_HOTWORDS_CHARS = 80

_VI_DIACRITIC_CHARS = frozenset(
    "àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩị"
    "òóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ"
)
_FOLDED_HONORIFICS = frozenset(
    "".join(c for c in unicodedata.normalize("NFD", h).replace("đ", "d") if unicodedata.category(c) != "Mn")
    for h in HONORIFICS
)
_VI_ONSETS = (
    "ngh", "ng", "nh", "ch", "gh", "kh", "ph", "th", "tr",
    "b", "c", "d", "g", "h", "k", "l", "m", "n", "r", "s", "t", "v", "x", "",
)
_VI_OPEN_VOWELS = frozenset({
    "a", "e", "i", "o", "u", "y",
    "ai", "ao", "au", "ay", "eo", "eu", "ia", "iu",
    "oa", "oe", "oi", "oo", "ua", "ue", "ui", "uu", "uy",
    "ieu", "oai", "oay", "uoi", "uou", "uya", "yeu",
})
_VI_CLOSED_VOWELS = frozenset({
    "a", "e", "i", "o", "u", "y",
    "ie", "oa", "oe", "oo", "ua", "ue", "uo", "uy", "uye", "ye",
})
_VI_CODAS = frozenset({"c", "ch", "m", "n", "ng", "nh", "p", "t"})
_ENGLISH_ASCII_STOPWORDS = frozenset({
    "admin", "bot", "boy", "bug", "can", "cat", "cloud", "clouds", "com", "cut",
    "demo", "dev", "dog", "fan", "fix", "fun", "get", "guest", "hit", "host",
    "hot", "log", "man", "max", "men", "min", "mod", "net", "not", "one", "org",
    "pan", "pin", "pop", "pro", "put", "red", "room", "run", "set", "sin", "sit",
    "six", "sun", "team", "ten", "test", "tin", "top", "user", "vip", "web", "win", "yes",
})
_COMMON_ASCII_VI_NAMES = frozenset({
    "an", "anh", "binh", "chau", "chi", "chung", "cong", "cuong", "danh", "duy", "duyen",
    "giang", "giao", "ha", "hai", "han", "hang", "hanh", "hau", "hien", "hiep", "hieu",
    "hoa", "hoai", "hoan", "hoang", "hong", "huan", "hue", "hung", "huong", "huy", "huyen",
    "kha", "khai", "khang", "khanh", "khiem", "khoa", "khoi", "khue", "kien", "kiet", "kieu",
    "kim", "la", "lam", "lan", "linh", "loan", "loc", "long", "luan", "luong", "ly", "mai",
    "manh", "minh", "my", "nam", "nga", "ngan", "nghi", "nghia", "ngoc", "nguyen", "nha",
    "nhan", "nhi", "nhien", "nhu", "nhung", "ninh", "oanh", "phan", "phat", "phi", "phong",
    "phu", "phuc", "phung", "phuong", "quan", "quang", "quoc", "quyen", "quynh", "sang",
    "son", "su", "sy", "tai", "tam", "tan", "thang", "thanh", "thao", "thi", "thien",
    "thinh", "tho", "thoa", "thom", "thu", "thuan", "thuy", "thuyen", "tien", "tin", "tinh",
    "toan", "tra", "tram", "tran", "trang", "tri", "trinh", "trong", "trung", "truong",
    "tu", "tuan", "tung", "tuyen", "tuyet", "uyen", "van", "vi", "viet", "vinh", "vu",
    "vuong", "vy", "xuan", "yen",
})
_VOWEL_SPLIT_RE = re.compile(r"^([aeiouy]+)(.*)$")


def _fold_ascii(text: str) -> str:
    t = unicodedata.normalize("NFD", text.lower()).replace("đ", "d")
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def _is_valid_vi_ascii_syllable(word: str) -> bool:
    """Kiểm tra 1 âm tiết chữ cái không dấu có tuân thủ đúng cấu trúc âm vị tiếng Việt không.

    Loại bỏ triệt để các handle tiếng Anh/nickname ghép nhiều âm tiết như `"clouds"`, `"migen"`,
    `"manhpo"`, `"admin"`, `"kevin"`, `"david"`...
    """
    w = word.lower()
    if not w or len(w) > 7 or not w.isascii() or not w.isalpha():
        return False
    if any(ch in "fjwz" for ch in w):
        return False

    if w.startswith("qu"):
        rest = w[2:]
        if not rest or rest[0] not in "aeiouy":
            return False
    elif w.startswith("gi"):
        if w == "gi" or (len(w) > 2 and w[2] not in "aeiouy"):
            rest = w[1:]  # vd: "gi", "gin" -> âm chính là "i"
        else:
            rest = w[2:]  # vd: "giang", "giao", "giau"
    else:
        rest = w
        for onset in _VI_ONSETS:
            if onset and w.startswith(onset):
                rest = w[len(onset) :]
                break
        else:
            if w[0] not in "aeiouy":
                return False

    m = _VOWEL_SPLIT_RE.match(rest)
    if not m:
        return False
    vowel, coda = m.group(1), m.group(2)
    if any(ch in "aeiouy" for ch in coda):
        return False  # Có 2 cụm nguyên âm tách rời trong 1 từ (vd: "manhpo", "migen") → không phải tiếng Việt
    if coda == "":
        return vowel in _VI_OPEN_VOWELS
    return coda in _VI_CODAS and vowel in _VI_CLOSED_VOWELS


def is_valid_vietnamese_name(raw_name: str | None) -> bool:
    """Chỉ giữ họ tên / biệt danh có dấu tiếng Việt hoặc tên tiếng Việt hợp lệ, loại bỏ handle tiếng Anh."""
    if not raw_name:
        return False
    cleaned = " ".join(unicodedata.normalize("NFC", raw_name).strip().split())
    if len(cleaned) < 2 or len(cleaned) > 45:
        return False
    words = cleaned.split()
    if not (1 <= len(words) <= 5):
        return False

    for w in words:
        if not w.isalpha() or len(w) > 8:
            return False
        if not all(("a" <= ch <= "z") or (ch in _VI_DIACRITIC_CHARS) for ch in w.lower()):
            return False

    has_vi_diacritic = any(ch in _VI_DIACRITIC_CHARS for ch in cleaned.lower())
    if has_vi_diacritic:
        # Mọi từ không dấu đi kèm trong cụm tên có dấu (vd: "chị clouds") cũng phải là âm tiết Việt hợp lệ
        for w in words:
            if w.isascii() and not _is_valid_vi_ascii_syllable(w):
                return False
        return True

    # Thuần ASCII (không dấu): kiểm tra chặt âm tiết Việt + loại từ tiếng Anh gây nhiễu
    core_words = words[1:] if len(words) > 1 and _fold_ascii(words[0]) in _FOLDED_HONORIFICS else words
    if not core_words:
        return False
    for w in core_words:
        wl = w.lower()
        if wl in _ENGLISH_ASCII_STOPWORDS or not _is_valid_vi_ascii_syllable(wl):
            return False

    # Tên riêng thuần ASCII phải được viết hoa chữ cái đầu hoặc nằm trong tập tên Việt phổ biến
    return any(w[0].isupper() or w.lower() in _COMMON_ASCII_VI_NAMES for w in core_words)


def filter_vietnamese_hotwords(candidates: list[str], max_chars: int = MAX_HOTWORDS_CHARS) -> str | None:
    """Lọc danh sách tên thành viên + biệt danh tiếng Việt sạch và cắt gọn nguyên tên `<= max_chars`."""
    kept: list[str] = []
    seen: set[str] = set()
    current_len = 0

    for raw in candidates:
        if not is_valid_vietnamese_name(raw):
            continue
        item = " ".join(unicodedata.normalize("NFC", raw).strip().split())
        key = item.casefold()
        if key in seen:
            continue
        added_len = len(item) if not kept else len(item) + 2  # +2 cho ", "
        if current_len + added_len > max_chars:
            continue
        seen.add(key)
        kept.append(item)
        current_len += added_len

    return ", ".join(kept) if kept else None


def build_stt_hints(db, workspace_id: int) -> tuple[str | None, str | None]:
    """Trả về `(initial_prompt_trung_tính, hotwords_tên_tiếng_Việt)` cho Faster-Whisper."""
    members = db.scalars(
        select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id).order_by(WorkspaceMember.joined_at)
    ).all()
    candidates: list[str] = []
    for m in members:
        if m.user and m.user.full_name:
            candidates.append(m.user.full_name)
        for nick in m.nicknames or []:
            if nick:
                candidates.append(nick)
    hotwords = filter_vietnamese_hotwords(candidates, max_chars=MAX_HOTWORDS_CHARS)
    return NEUTRAL_VI_INITIAL_PROMPT, hotwords


def stt_supports_hotwords(stt) -> bool:
    """Kiểm tra `stt.transcribe` có hỗ trợ tham số `hotwords` không (tránh làm gãy `FakeSTT` trong test)."""
    try:
        params = inspect.signature(stt.transcribe).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "hotwords" or p.kind == inspect.Parameter.VAR_KEYWORD for p in params)


def build_initial_prompt(db, workspace_id: int) -> str | None:
    """Tạo câu gợi ý cho Whisper chứa tên + biệt danh thành viên nhóm (giữ tương thích ngược).

    Ví dụ: "Cuộc họp nhóm. Thành viên: Nguyễn Văn Nam (Nam, anh Nam), Trần Thị Lan (Lan)."
    Whisper coi đây là "đoạn văn phía trước" nên có xu hướng viết đúng các tên này.
    """
    members = db.scalars(select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id)).all()
    if not members:
        return None
    parts = []
    for m in members:
        nick = f" ({', '.join(m.nicknames)})" if m.nicknames else ""
        parts.append(f"{m.user.full_name}{nick}")
    return ("Cuộc họp nhóm. Thành viên: " + ", ".join(parts) + ".")[:800]


def process_meeting_job(meeting_id: int) -> dict:
    """Chuyển file ghi âm của cuộc họp thành văn bản, cập nhật tiến độ theo thời gian thực."""
    with SessionLocal() as db:
        m = db.get(Meeting, meeting_id)
        if m is None:  # cuộc họp đã bị xóa trong lúc chờ
            return {"skipped": True}
        path = audio_abspath(m)
        if path is None or not path.exists():
            m.status, m.error = MeetingStatus.FAILED, "Không tìm thấy file ghi âm trên máy chủ"
            db.commit()
            notify_meeting(m)
            return {"error": m.error}

        m.status, m.progress, m.error = MeetingStatus.TRANSCRIBING, 0, None
        db.commit()
        notify_meeting(m)

        # File ghi trực tiếp trên trình duyệt (.webm) thiếu thời lượng → sửa để tua được
        if fix_webm_duration(path):
            try:
                m.audio_size = path.stat().st_size
                db.commit()
            except (StaleDataError, ObjectDeletedError):
                db.rollback()
                return {"skipped": "deleted"}

        # Báo tiến độ: tối đa ~1 lần/giây và chỉ khi tăng ≥ 1% → không "spam" CSDL và Redis
        last = {"pct": 0, "t": 0.0}
        deleted = {"flag": False}

        def on_progress(p: float) -> None:
            if deleted["flag"]:
                return
            pct = min(99, int(p * 100))
            now = time.monotonic()
            if pct > last["pct"] and now - last["t"] >= 1.0:
                last.update(pct=pct, t=now)
                try:
                    m.progress = pct
                    db.commit()
                except (StaleDataError, ObjectDeletedError):
                    db.rollback()
                    deleted["flag"] = True
                    return
                notify_meeting(m)

        try:
            stt = get_stt_provider()  # lần đầu: nạp mô hình vào GPU (~5–10 giây), các lần sau dùng lại
            if stt_supports_hotwords(stt):
                prompt, hotwords = build_stt_hints(db, m.workspace_id)
                result = stt.transcribe(
                    str(path),
                    language="vi",
                    on_progress=on_progress,
                    initial_prompt=prompt,
                    hotwords=hotwords,
                )
            else:
                result = stt.transcribe(
                    str(path),
                    language="vi",
                    on_progress=on_progress,
                    initial_prompt=build_initial_prompt(db, m.workspace_id),
                )
        except Exception as e:  # noqa: BLE001
            log.exception("Lỗi chuyển giọng nói cuộc họp %s", meeting_id)
            db.rollback()
            db.expire_all()
            m = db.get(Meeting, meeting_id)
            if m is None:
                return {"skipped": "deleted"}
            m.status = MeetingStatus.FAILED
            m.error = f"Lỗi xử lý ghi âm: {type(e).__name__}: {str(e)[:300]}"
            try:
                db.commit()
            except (StaleDataError, ObjectDeletedError):
                db.rollback()
                return {"skipped": "deleted"}
            notify_meeting(m)
            return {"error": m.error}

        if getattr(stt, "prompt_echo", False):
            log.info("Cuộc họp %s: Whisper chép lại gợi ý tên → đã chạy lại không dùng gợi ý", meeting_id)
        dropped = getattr(stt, "dropped", None)
        if dropped:
            log.info("Cuộc họp %s: đã lọc %d câu nghi ảo giác: %s", meeting_id, len(dropped), dropped)

        # Kiểm tra lại cuộc họp có thể đã bị xóa trong lúc Whisper đang chạy (#14)
        db.expire_all()
        m = db.get(Meeting, meeting_id)
        if m is None:
            return {"skipped": "deleted"}

        # Không nhận ra câu nói nào (file nhạc, im lặng, quá ồn...) → báo lỗi rõ ràng thay vì
        # "Đã có bản ghi" mà trống trơn
        if not result.segments:
            m.status = MeetingStatus.FAILED
            m.error = (
                "Không nhận ra lời nói trong file ghi âm. File có thể là nhạc, im lặng, hoặc quá ồn. "
                "Hệ thống chỉ xử lý ghi âm giọng nói (cuộc họp, cuộc gọi...)."
            )
            try:
                db.commit()
            except (StaleDataError, ObjectDeletedError):
                db.rollback()
                return {"skipped": "deleted"}
            notify_meeting(m)
            return {"error": m.error, "dropped": dropped or []}

        tr = m.transcript or Transcript(meeting_id=m.id)
        tr.segments = [s.__dict__ for s in result.segments]
        tr.full_text = result.text
        tr.language = result.language
        tr.stt_model = result.model
        tr.duration_sec = result.duration_sec
        tr.processing_sec = result.processing_sec
        tr.edited = False
        db.add(tr)
        m.status, m.progress = MeetingStatus.TRANSCRIBED, 100
        try:
            db.commit()
        except (StaleDataError, ObjectDeletedError, IntegrityError):
            db.rollback()
            db.expire_all()
            if db.get(Meeting, meeting_id) is None:
                return {"skipped": "deleted"}
            raise
        notify_meeting(m)
        log.info(
            "Cuộc họp %s: %.0fs audio, xử lý %.1fs (%s)",
            meeting_id,
            result.duration_sec,
            result.processing_sec,
            result.model,
        )
        return {"duration_sec": result.duration_sec, "processing_sec": result.processing_sec, "segments": len(result.segments)}


def workspace_members(db, workspace_id: int) -> list[MemberInfo]:
    """Danh sách thành viên + biệt danh — đưa vào prompt cho LLM và dùng để ghép tên."""
    members = db.scalars(
        select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id).order_by(WorkspaceMember.joined_at)
    ).all()
    return [MemberInfo(user_id=m.user_id, full_name=m.user.full_name, nicknames=list(m.nicknames or [])) for m in members]


# Kết quả ghép tên mà KHÔNG có tên riêng để giao theo tên chữ (F20): đại từ tự nhận, "cả nhóm"
_NO_NAME_MATCHES = {"self", "group"}


def _who(assignee_id: int | None, name: str | None) -> tuple[str, object] | None:
    """Người làm của một đầu việc, để so trùng: theo tài khoản nếu có, không thì theo tên chữ."""
    if assignee_id is not None:
        return ("id", assignee_id)
    key = name_key(name)
    return ("name", key) if key else None


def _find_pushed_duplicate(title: str, who: tuple[str, object] | None, pushed: list[ExtractedTask]) -> int | None:
    """Tóm tắt lại sau khi đã đẩy lên bảng: việc mới có trùng một thẻ đã tạo từ cuộc họp này không?

    Trùng = cùng việc (`same_task` của GĐ4) và cùng người làm. Việc mới không rõ người làm
    (vd. "anh" tự nhận) mà trùng nội dung thì cũng coi là trùng — người duyệt đã chọn người lúc đẩy.
    """
    for d in pushed:
        if d.task_id is None:  # thẻ đã bị xóa khỏi bảng → không còn "trên bảng"
            continue
        if not same_task(d.title, title):
            continue
        if who is None or who == _who(d.assignee_id, d.assignee_name or d.raw_assignee):
            return d.task_id
    return None


def status_after_ai(m: Meeting) -> str:
    """Trạng thái hợp lý khi không có job nào đang chạy (dùng khi tóm tắt lỗi)."""
    if m.summary is None:
        return MeetingStatus.TRANSCRIBED
    drafts = m.extracted_tasks
    has_pending = any(d.status == ExtractedTaskStatus.PENDING for d in drafts)
    has_pushed = any(d.status == ExtractedTaskStatus.ACCEPTED for d in drafts)
    return MeetingStatus.DONE if has_pushed and not has_pending else MeetingStatus.REVIEW


def summarize_meeting_job(meeting_id: int) -> dict:
    """Giai đoạn 4: gọi LLM tóm tắt bản ghi + trích xuất đầu việc, rồi lưu thành BẢN NHÁP chờ duyệt.

    Lỗi (hết hạn mức Gemini, mất mạng...) KHÔNG làm mất bản ghi: cuộc họp quay về trạng thái
    trước đó kèm thông báo lỗi, người dùng bấm tóm tắt lại là được.
    """
    with SessionLocal() as db:
        m = db.get(Meeting, meeting_id)
        if m is None:  # cuộc họp đã bị xóa trong lúc chờ
            return {"skipped": True}
        tr = m.transcript
        segments = list(tr.segments) if tr else []
        meeting_date, workspace_id = m.meeting_date, m.workspace_id

        m.status, m.progress, m.error, m.status_note = MeetingStatus.SUMMARIZING, 5, None, None
        db.commit()
        notify_meeting(m)

        def on_progress(p: float) -> None:
            try:
                m.progress = min(95, 5 + int(p * 90))
                db.commit()
            except (StaleDataError, ObjectDeletedError):
                db.rollback()
                return
            notify_meeting(m)

        def on_notice(message: str) -> None:
            """Mô hình chính quá tải → hiện thông báo "đã chuyển sang mô hình dự phòng…" ngay lúc chuyển."""
            try:
                m.status_note = message
                db.commit()
            except (StaleDataError, ObjectDeletedError):
                db.rollback()
                return
            notify_meeting(m)

        def fail(message: str) -> dict:
            db.rollback()
            db.expire_all()
            mm = db.get(Meeting, meeting_id)
            if mm is None:
                return {"skipped": True}
            # Còn biên bản cũ thì vẫn ở bước duyệt / hoàn tất; chưa có thì quay về "đã có bản ghi"
            mm.status = status_after_ai(mm)
            mm.progress = 100
            mm.error = message
            mm.status_note = None
            db.commit()
            notify_meeting(mm)
            return {"error": message}

        try:
            settings = get_settings()
            if settings.LLM_PROVIDER == "ollama":
                unload_fn = getattr(stt_module, "unload_stt_provider", None)
                if callable(unload_fn):
                    unload_fn()
            llm = get_llm_provider()
            result = extract_meeting(
                llm,
                segments,
                meeting_date,
                workspace_members(db, workspace_id),
                on_progress=on_progress,
                chunk_chars=settings.LLM_CHUNK_CHARS or None,
                on_notice=on_notice,
            )
        except LLMError as e:  # lỗi đã có thông báo tiếng Việt rõ ràng
            log.warning("Cuộc họp %s: tóm tắt thất bại: %s", meeting_id, e)
            return fail(f"Tóm tắt thất bại: {e}")
        except Exception as e:  # noqa: BLE001
            log.exception("Lỗi tóm tắt cuộc họp %s", meeting_id)
            return fail(f"Tóm tắt thất bại: {type(e).__name__}: {str(e)[:300]}")

        db.expire_all()
        m = db.get(Meeting, meeting_id)
        if m is None:  # bị xóa trong lúc LLM đang chạy
            return {"skipped": True}

        sm = m.summary or MeetingSummary(meeting_id=m.id)
        sm.summary = result.summary
        sm.llm_model = result.llm_model
        sm.fallback_from = result.fallback_from
        sm.chunk_count = result.chunk_count
        sm.processing_sec = result.processing_sec
        sm.input_tokens = result.input_tokens
        sm.output_tokens = result.output_tokens
        sm.created_at = func.now()  # tóm tắt lại → tính là biên bản mới
        db.add(sm)

        # Thay đầu việc NHÁP cũ bằng kết quả mới. Đầu việc ĐÃ ĐẨY lên bảng được giữ lại (truy vết F18).
        pushed = [d for d in m.extracted_tasks if d.status == ExtractedTaskStatus.ACCEPTED]
        db.query(ExtractedTask).filter(
            ExtractedTask.meeting_id == m.id, ExtractedTask.status != ExtractedTaskStatus.ACCEPTED
        ).delete()
        start = max((d.position for d in pushed), default=-1) + 1
        for pos, it in enumerate(result.items, start=start):
            # F20: tên chưa khớp tài khoản nào → giữ làm tên dạng chữ để vẫn đẩy được lên bảng
            name = it.raw_assignee if it.assignee_id is None and it.assignee_match not in _NO_NAME_MATCHES else None
            dup = _find_pushed_duplicate(it.title, _who(it.assignee_id, name), pushed)
            db.add(
                ExtractedTask(
                    meeting_id=m.id,
                    position=pos,
                    assignee_name=name,
                    selected=dup is None,  # đã có trên bảng → bỏ tick sẵn
                    duplicate_of_task_id=dup,
                    title=it.title,
                    raw_assignee=it.raw_assignee,
                    assignee_id=it.assignee_id,
                    assignee_match=it.assignee_match,
                    assignee_score=it.assignee_score,
                    assignee_candidates=it.assignee_candidates,
                    due_text=it.due_text,
                    due_date=it.due_date,
                    due_approximate=it.due_approximate,
                    priority=it.priority,
                    evidence_quote=it.evidence_quote,
                    evidence_found=it.evidence_found,
                    evidence_segment=it.evidence_segment,
                    evidence_start=it.evidence_start,
                )
            )
        m.status, m.progress, m.error, m.status_note = MeetingStatus.REVIEW, 100, None, None
        db.commit()
        notify_meeting(m)
        log.info(
            "Cuộc họp %s: tóm tắt xong bằng %s%s trong %.1fs — %d đầu việc, %d đoạn, %d + %d token",
            meeting_id, result.llm_model,
            f" (dự phòng thay cho {result.fallback_from})" if result.fallback_from else "",
            result.processing_sec, len(result.items),
            result.chunk_count, result.input_tokens, result.output_tokens,
        )
        return {"tasks": len(result.items), "chunks": result.chunk_count, "processing_sec": result.processing_sec}
