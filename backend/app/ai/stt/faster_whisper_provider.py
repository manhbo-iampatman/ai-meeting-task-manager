"""STT chạy trên máy bằng faster-whisper (Whisper tối ưu bằng CTranslate2).

Các tham số quan trọng (sẽ giải thích kỹ khi bảo vệ):
- compute_type="int8_float16": lượng tử hóa trọng số về int8 → tốn ít VRAM
  (vừa GPU 4GB) mà độ chính xác giảm không đáng kể.
- Tiền xử lý âm thanh trong RAM (`preprocess_audio_for_stt`): lọc ù trầm < 80 Hz,
  cổng chặn nhiễu + AGC cho mic nhỏ tiếng và bù nhẹ phụ âm cao cho mic Bluetooth bị đục
  mà không sửa file gốc trên đĩa.
- vad_filter=True (threshold=0.38, min_silence_duration_ms=450, speech_pad_ms=400):
  dùng Silero VAD bỏ khoảng lặng đủ nhạy với giọng nhỏ, giảm hiện tượng "bịa chữ".
- condition_on_previous_text=False, temperature=(0.0, 0.2, 0.4), repetition_penalty=1.05:
  chống lặp dây chuyền cuối file và tránh tràn ngữ cảnh 448 token trên tiếng Việt
  (tuyệt đối không chặn cứng n-gram trên BPE tiếng Việt để tránh biến dạng ký tự ngoại lai).
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import re
import time
import unicodedata

import numpy as np

from app.ai.audio_preprocess import preprocess_audio_for_stt
from app.ai.audio_safe import detect_audio_format, validate_safe_path_syntax
from app.ai.cuda_setup import setup_cuda_dlls
from app.ai.stt.base import ProgressCallback, Segment, TranscriptResult

log = logging.getLogger(__name__)

SENTENCE_END = (".", "?", "!", "…")

# "Ảo giác" (hallucination) của Whisper: khi gặp im lặng / tiếng ồn, mô hình hay TỰ BỊA
# ra câu chào cuối video YouTube (vì dữ liệu huấn luyện có rất nhiều video kiểu này).
# Danh sách các mẫu hay gặp với tiếng Việt (so khớp không dấu, không phân biệt hoa thường).
HALLUCINATION_PATTERNS = [
    r"subscribe",
    r"dang ky kenh",
    r"like (va|and) share",
    r"khong bo lo nhung video",
    r"cam on cac ban da (theo doi|xem|lang nghe)",
    r"hen gap lai (cac ban )?trong (nhung|cac) video",
    r"la la school",
    r"ghien mi go",
    r"phu de (boi|duoc thuc hien)",
    r"amara\.org",
]
_HALLU_RE = re.compile("|".join(HALLUCINATION_PATTERNS))

_REPEAT_SEPARATORS = ("", ",", ";", ".", "…", "...")
_TOKEN_RE = re.compile(r"^([^\w]*)(\w+(?:[-']\w+)*)([^\w]*)$")
_MISSING_COMMA_SPACE_RE = re.compile(r",(?=[^\W\d_])")


def _fold(text: str) -> str:
    """Bỏ dấu tiếng Việt + chữ thường: "Đăng Ký Kênh" → "dang ky kenh"."""
    t = unicodedata.normalize("NFD", text.lower()).replace("đ", "d")
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def is_hallucination(seg) -> bool:
    """Đoạn có phải do Whisper bịa ra không?

    1) Mô hình vừa cho rằng "nhiều khả năng không có tiếng nói" (no_speech_prob cao)
       vừa không tự tin vào chữ sinh ra (avg_logprob thấp) → bỏ.
    2) Khớp mẫu câu ảo giác đã biết → bỏ.
    """
    no_speech = getattr(seg, "no_speech_prob", 0.0) or 0.0
    logprob = getattr(seg, "avg_logprob", 0.0) or 0.0
    if no_speech > 0.6 and logprob < -0.8:
        return True
    return is_hallucination_text(seg.text)


def is_hallucination_text(text: str) -> bool:
    return bool(_HALLU_RE.search(_fold(text)))


def _norm_words(text: str) -> list[str]:
    """Chuẩn hóa NFC chữ thường, GIỮ NGUYÊN dấu tiếng Việt → danh sách từ."""
    return re.findall(r"\w+", unicodedata.normalize("NFC", text).lower())


def _is_contiguous_subseq(needle: list[str], haystack: list[str]) -> bool:
    n, m = len(needle), len(haystack)
    if n == 0 or n > m:
        return False
    return any(haystack[i : i + n] == needle for i in range(m - n + 1))


def _prompt_clauses(text: str | None) -> list[list[str]]:
    if not text:
        return []
    out: list[list[str]] = []
    for part in re.split(r"[,.;:()\[\]!?\n]+", text):
        w = _norm_words(part)
        if w:
            out.append(w)
    return out


def _is_prompt_sentence_echo(text: str, prompt: str | None) -> bool:
    """Câu có chép nguyên văn (hoặc gần nguyên văn) một đoạn dài ≥ 5 từ của `initial_prompt` không."""
    if not prompt:
        return False
    words = _norm_words(text)
    if len(words) < 5:
        return False
    p_words = _norm_words(prompt)
    if _is_contiguous_subseq(words, p_words):
        return True
    from rapidfuzz import fuzz

    joined_t = " ".join(words)
    joined_p = " ".join(p_words)
    return len(joined_t) >= 0.5 * len(joined_p) and fuzz.partial_ratio(joined_t, joined_p) >= 90


def is_prompt_echo(text: str, prompt: str | None, hotwords: str | None = None) -> bool:
    """Whisper có đang CHÉP LẠI câu gợi ý (`initial_prompt` / `hotwords`) không?

    So khớp CÓ DẤU theo cụm từ / mệnh đề liên tiếp (không gom thành tập từ không dấu rời rạc),
    nên các câu ngắn tự nhiên ("Đầy đủ.", "Nhóm mình.", "Bản ghi đâu?", "Anh Nam.") không bị
    nhận nhầm là chép lại gợi ý.
    """
    if not prompt and not hotwords:
        return False
    words = _norm_words(text)
    # Câu 1–2 từ ("Đầy đủ.", "Nhóm mình.", "Anh Nam.") là lời nói thông thường, không phải echo
    if len(words) < 3:
        return False

    p_words = _norm_words(prompt) if prompt else []
    # 1. Chép nguyên văn một đoạn liên tiếp ≥ 4 từ của `initial_prompt` (hoặc gần khớp ≥ 5 từ)
    if len(words) >= 4 and _is_contiguous_subseq(words, p_words):
        return True
    if _is_prompt_sentence_echo(text, prompt):
        return True

    # 2. Khớp trọn một mệnh đề / tên đầy đủ ≥ 3 từ trong `prompt` hoặc `hotwords`
    p_clauses = _prompt_clauses(prompt)
    hw_entries = _prompt_clauses(hotwords)
    if any(words == entry for entry in p_clauses + hw_entries if len(entry) >= 3):
        return True

    # 3. Chép gộp nhiều mục `hotwords` / mệnh đề tên liên tiếp (vd. "Trần Đức Mạnh, anh Mạnh, Nguyễn Thị Lan")
    hint_phrases = [c for c in hw_entries if len(c) >= 2] + [c for c in p_clauses if len(c) >= 3]
    if hint_phrases:
        n = len(words)
        dp = [False] * (n + 1)
        dp[0] = True
        for i in range(n):
            if not dp[i]:
                continue
            for phrase in hint_phrases:
                pl = len(phrase)
                if i + pl <= n and words[i : i + pl] == phrase:
                    dp[i + pl] = True
        if dp[n]:
            return True

    return False


@dataclass
class _WordTok:
    raw: str
    prefix: str
    core: str
    suffix: str
    norm: str

    def render(self) -> str:
        return f"{self.prefix}{self.core}{self.suffix}" if self.core else self.raw


def _parse_word_tokens(text: str) -> list[_WordTok]:
    spaced = _MISSING_COMMA_SPACE_RE.sub(", ", text)
    out: list[_WordTok] = []
    for raw in spaced.split():
        m = _TOKEN_RE.match(raw)
        if not m:
            out.append(_WordTok(raw=raw, prefix="", core="", suffix="", norm=""))
            continue
        prefix, core, suffix = m.group(1), m.group(2), m.group(3)
        norm = unicodedata.normalize("NFC", core).lower()
        out.append(_WordTok(raw=raw, prefix=prefix, core=core, suffix=suffix, norm=norm))
    return out


def collapse_consecutive_repeats(text: str) -> str:
    """Gọt sạch lỗi lặp từ / cụm 1–5 từ liên tiếp bệnh lý (≥ 3 lần liên tiếp).

    Ví dụ: `"sử dụng, sử dụng, sử dụng, sử dụng"` → `"sử dụng"`.
    Chỉ gọt khi lặp **từ 3 lần liên tiếp trở lên**, giữ nguyên 100% từ láy tiếng Việt
    tự nhiên hoặc cách nói nhấn mạnh 2 lần (`"nhanh nhanh"`, `"từ từ"`, `"đi đi lại lại"`).
    """
    if not text or not text.strip():
        return text.strip() if text else ""

    tokens = _parse_word_tokens(text)
    if len(tokens) < 3:
        return text.strip()

    for _ in range(6):
        changed = False
        # Xét chu kỳ nhỏ trước (k = 1..5) để chuỗi lặp 6 lần cụm 2 từ gộp thẳng về 1 lần
        for k in range(1, 6):
            if len(tokens) < 3 * k:
                break
            new_tokens: list[_WordTok] = []
            i = 0
            n = len(tokens)
            while i < n:
                if i + 3 * k > n:
                    new_tokens.append(tokens[i])
                    i += 1
                    continue

                base = tokens[i : i + k]
                valid_base = (
                    all(bool(t.norm) for t in base)
                    and all(t.suffix == "" for t in base[:-1])
                    and all(t.prefix == "" for t in base[1:])
                    and base[-1].suffix in _REPEAT_SEPARATORS
                )
                if not valid_base:
                    new_tokens.append(tokens[i])
                    i += 1
                    continue

                reps = 1
                while i + (reps + 1) * k <= n:
                    prev_last = tokens[i + reps * k - 1]
                    if prev_last.suffix not in _REPEAT_SEPARATORS:
                        break
                    cand = tokens[i + reps * k : i + (reps + 1) * k]
                    if (
                        all(cand[r].norm == base[r].norm and cand[r].prefix == "" for r in range(k))
                        and all(cand[r].suffix == "" for r in range(k - 1))
                    ):
                        reps += 1
                    else:
                        break

                if reps >= 3:
                    last_suffix = tokens[i + reps * k - 1].suffix
                    for r in range(k - 1):
                        new_tokens.append(base[r])
                    last_tok = base[-1]
                    new_tokens.append(
                        _WordTok(
                            raw="",
                            prefix=last_tok.prefix,
                            core=last_tok.core,
                            suffix=last_suffix,
                            norm=last_tok.norm,
                        )
                    )
                    i += reps * k
                    changed = True
                else:
                    new_tokens.append(tokens[i])
                    i += 1
            tokens = new_tokens
        if not changed:
            break

    return " ".join(t.render() for t in tokens).strip()


MIN_WORDS = 3  # câu quá ngắn ("Dạ.", "Vâng ạ.") thì gộp với câu sau
MAX_WORDS = 60  # câu quá dài (nói liền không dấu chấm) thì cắt bớt cho dễ đọc


def split_sentences(seg) -> list[Segment]:
    """Whisper trả về các "đoạn" dài tới 30 giây, có khi gồm nhiều câu.

    Dựa vào mốc thời gian từng từ (word timestamps), tách thành từng CÂU có mốc
    riêng → giao diện bấm vào câu nào thì tua audio tới đúng câu đó, và ở Giai đoạn 4
    AI trích dẫn được chính xác câu gốc làm bằng chứng cho mỗi đầu việc.
    """
    words = getattr(seg, "words", None)
    if not words:
        return [Segment(start=round(seg.start, 2), end=round(seg.end, 2), text=seg.text.strip())]

    out: list[Segment] = []
    buf: list = []

    def flush() -> None:
        text = "".join(w.word for w in buf).strip()
        if text:
            out.append(Segment(start=round(buf[0].start, 2), end=round(buf[-1].end, 2), text=text))
        buf.clear()

    for w in words:
        buf.append(w)
        ends = w.word.strip().endswith(SENTENCE_END)
        if (ends and len(buf) >= MIN_WORDS) or len(buf) >= MAX_WORDS:
            flush()
    if buf:
        if out and len(buf) < MIN_WORDS:  # phần đuôi quá ngắn → nối vào câu trước
            last = out.pop()
            buf_text = "".join(w.word for w in buf).strip()
            out.append(Segment(start=last.start, end=round(buf[-1].end, 2), text=f"{last.text} {buf_text}"))
        else:
            flush()
    return out


class FasterWhisperProvider:
    def __init__(
        self,
        model_size: str = "large-v3",
        device: str = "cuda",
        compute_type: str = "int8_float16",
        download_root: str | None = None,
    ):
        setup_cuda_dlls()
        from faster_whisper import WhisperModel  # import muộn: chỉ worker AI cần

        if device == "cpu" and "float16" in compute_type:
            compute_type = "int8"  # CPU không hỗ trợ float16
        self.name = f"faster-whisper/{model_size}"
        self.model = WhisperModel(model_size, device=device, compute_type=compute_type, download_root=download_root)

    def _ensure_model_loaded(self) -> None:
        """Tự nạp lại mô hình vào GPU nếu trước đó đã nhả VRAM cho Ollama."""
        ct2_model = getattr(self.model, "model", None)
        if getattr(ct2_model, "model_is_loaded", True) is False:
            log.info("Nạp lại mô hình CTranslate2 vào VRAM: %s", self.name)
            ct2_model.load_model()

    def _prepare_audio_input(self, audio_path: str | Path | np.ndarray) -> str | np.ndarray:
        """Xác thực container an toàn rồi giải mã & tiền xử lý trong RAM.

        Tuyệt đối KHÔNG giao file thật trên đĩa (đặc biệt file playlist/`ffconcat` hoặc định dạng lạ)
        trực tiếp cho `WhisperModel.transcribe()` (vì `faster_whisper` gọi `av.open` không allowlist).
        """
        if isinstance(audio_path, np.ndarray):
            return preprocess_audio_for_stt(audio_path)
        path = validate_safe_path_syntax(audio_path)
        if not path.exists():
            # Chỉ giữ tương thích với đường dẫn giả lập không tồn tại trong unit test dùng FakeModel;
            # mọi URL/giao thức FFmpeg đều đã bị validate_safe_path_syntax chặn ở trên.
            return str(path)
        detect_audio_format(path)
        return preprocess_audio_for_stt(path)

    def transcribe(
        self,
        audio_path: str | Path | np.ndarray,
        language: str | None = "vi",
        on_progress: ProgressCallback | None = None,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
    ) -> TranscriptResult:
        t0 = time.perf_counter()
        self._ensure_model_loaded()
        self.dropped: list[str] = []  # các câu bị lọc vì nghi ảo giác (ghi log để báo cáo)
        self.prompt_echo = False

        audio_input = self._prepare_audio_input(audio_path)
        segments, info = self._run(audio_input, language, on_progress, initial_prompt, hotwords)

        # Phát hiện Whisper chép lại gợi ý (initial_prompt hoặc hotwords) → chỉ chạy lại KHÔNG dùng
        # gợi ý khi tỷ lệ câu chép lại đủ lớn (≥ 30% số câu hoặc ký tự), tránh 1 câu đơn lẻ trong
        # cuộc họp dài làm hủy toàn bộ kết quả và chạy Whisper lần 2.
        if (initial_prompt or hotwords) and segments:
            echo_flags = [is_prompt_echo(s.text, initial_prompt, hotwords) for s in segments]
            echo_count = sum(echo_flags)
            if echo_count:
                total_chars = max(sum(len(s.text) for s in segments), 1)
                echo_chars = sum(len(s.text) for s, is_e in zip(segments, echo_flags, strict=True) if is_e)
                if echo_count / len(segments) >= 0.3 or echo_chars / total_chars >= 0.3:
                    self.prompt_echo = True
                    self.dropped += [s.text for s, is_e in zip(segments, echo_flags, strict=True) if is_e]
                    segments, info = self._run(audio_input, language, on_progress, None, None)
                else:
                    # Nếu chỉ 1 vài khoảng lặng bị chép nguyên câu prompt dài → bỏ riêng câu đó, giữ bản ghi còn lại
                    kept: list[Segment] = []
                    for s, is_e in zip(segments, echo_flags, strict=True):
                        if is_e and _is_prompt_sentence_echo(s.text, initial_prompt):
                            self.dropped.append(s.text)
                        else:
                            kept.append(s)
                    segments = kept

        return TranscriptResult(
            text=" ".join(s.text for s in segments),
            segments=segments,
            language=info.language,
            duration_sec=round(info.duration, 2),
            processing_sec=round(time.perf_counter() - t0, 2),
            model=self.name,
        )

    def _run(self, audio_input, language, on_progress, initial_prompt, hotwords=None):
        segments_iter, info = self.model.transcribe(
            audio_input,
            language=language,
            beam_size=5,
            temperature=(0.0, 0.2, 0.4),
            repetition_penalty=1.05,
            vad_filter=True,
            vad_parameters={
                "threshold": 0.38,
                "min_silence_duration_ms": 450,
                "speech_pad_ms": 400,
            },
            initial_prompt=initial_prompt,
            hotwords=hotwords,
            # Không dựa vào câu trước khi giải mã câu sau → tránh lặp dây chuyền & tràn 448 token
            condition_on_previous_text=False,
            # Lấy mốc thời gian của TỪNG TỪ → tách được đoạn theo câu (xem split_sentences)
            word_timestamps=True,
            # Gặp khoảng lặng > 2 giây mà nghi là ảo giác → bỏ qua khoảng lặng đó
            hallucination_silence_threshold=2.0,
        )

        # segments_iter là generator: mô hình chỉ thực sự chạy khi ta duyệt qua
        segments: list[Segment] = []
        for s in segments_iter:
            no_speech = getattr(s, "no_speech_prob", 0.0) or 0.0
            logprob = getattr(s, "avg_logprob", 0.0) or 0.0
            if no_speech > 0.6 and logprob < -0.8:  # cả đoạn nghi không có tiếng nói
                self.dropped.append(s.text.strip())
            else:
                # Lọc ảo giác & gọt lặp từ liên tiếp theo TỪNG CÂU
                for sent in split_sentences(s):
                    cleaned = collapse_consecutive_repeats(sent.text)
                    if not cleaned:
                        continue
                    if is_hallucination_text(cleaned):
                        self.dropped.append(cleaned)
                    else:
                        sent.text = cleaned
                        segments.append(sent)
            if on_progress and info.duration:
                on_progress(min(s.end / info.duration, 1.0))
        return segments, info
