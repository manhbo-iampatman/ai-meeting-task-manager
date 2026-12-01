"""Chọn bộ STT theo cấu hình. Mô hình được nạp 1 lần rồi giữ lại trong RAM/VRAM.

STT_PROVIDER = local (Whisper trên máy) | elevenlabs | gemini (đám mây). Bộ đám mây được bọc
`FallbackSTTProvider`: lỗi thì tự chạy Whisper trên máy (STT_FALLBACK_LOCAL).

Hỗ trợ `unload_stt_provider()` để tạm nhả VRAM (trên GPU 4GB như RTX 3050) trước khi
chạy LLM cục bộ (Ollama), và tự động nạp lại (`load_model()`) khi gọi `get_stt_provider()`.
"""

import gc
import logging

from app.ai.stt.base import STTProvider
from app.core.config import get_settings

log = logging.getLogger(__name__)

_provider: STTProvider | None = None


def _clear_cuda_cache() -> None:
    gc.collect()
    try:
        import torch  # type: ignore[import-not-found]

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001
        pass


def unload_stt_provider() -> None:
    """Giải phóng trọng số Whisper khỏi VRAM để nhường bộ nhớ GPU cho tác vụ khác (vd: Ollama)."""
    global _provider
    if _provider is None:
        return

    ct2_model = getattr(getattr(_provider, "model", None), "model", None)
    unload_fn = getattr(ct2_model, "unload_model", None)
    if callable(unload_fn):
        try:
            if getattr(ct2_model, "model_is_loaded", True):
                unload_fn()
                log.info("Đã tạm nhả mô hình STT (%s) khỏi VRAM", getattr(_provider, "name", "stt"))
        except Exception:  # noqa: BLE001
            log.warning("Không gọi được unload_model(), giải phóng toàn bộ STT provider", exc_info=True)
            _provider = None
    else:
        _provider = None

    _clear_cuda_cache()


def get_stt_provider() -> STTProvider:
    global _provider
    if _provider is not None:
        ct2_model = getattr(getattr(_provider, "model", None), "model", None)
        if ct2_model is not None and getattr(ct2_model, "model_is_loaded", True) is False:
            try:
                ct2_model.load_model()
                log.info("Đã nạp lại mô hình STT (%s) vào GPU", getattr(_provider, "name", "stt"))
            except Exception:  # noqa: BLE001
                log.warning("Nạp lại mô hình STT bằng load_model() thất bại, khởi tạo lại từ đầu", exc_info=True)
                _provider = None

    if _provider is None:
        _provider = _build_provider()
    return _provider


def _make_local_whisper():
    from app.ai.stt.faster_whisper_provider import FasterWhisperProvider

    s = get_settings()
    return FasterWhisperProvider(
        model_size=s.WHISPER_MODEL,
        device=s.WHISPER_DEVICE,
        compute_type=s.WHISPER_COMPUTE_TYPE,
        download_root=s.WHISPER_MODEL_DIR,
    )


def _build_provider() -> STTProvider:
    """Chọn bộ nhận dạng theo STT_PROVIDER. Bộ đám mây luôn được bọc dự phòng Whisper (nếu bật)."""
    s = get_settings()
    if s.STT_PROVIDER == "local":
        return _make_local_whisper()
    if s.STT_PROVIDER == "elevenlabs":
        from app.ai.stt.elevenlabs_provider import ElevenLabsProvider

        primary = ElevenLabsProvider(
            api_key=s.ELEVENLABS_API_KEY,
            model_id=s.ELEVENLABS_STT_MODEL,
            timeout_sec=s.STT_CLOUD_TIMEOUT_SEC,
            use_keyterms=s.STT_KEYTERMS,
        )
    elif s.STT_PROVIDER == "gemini":
        from app.ai.stt.gemini_provider import GeminiTranscribeProvider

        primary = GeminiTranscribeProvider(
            api_key=s.GEMINI_API_KEY,
            model=s.GEMINI_STT_MODEL,
            chunk_sec=s.GEMINI_STT_CHUNK_SEC,
            timeout_sec=s.STT_CLOUD_TIMEOUT_SEC,
        )
    else:  # pragma: no cover - Literal trong config đã chặn
        raise ValueError(f"STT_PROVIDER không hợp lệ: {s.STT_PROVIDER}")

    from app.ai.stt.fallback import FallbackSTTProvider

    log.info("Bộ nhận dạng giọng nói: %s (dự phòng Whisper: %s)", primary.name, "bật" if s.STT_FALLBACK_LOCAL else "tắt")
    return FallbackSTTProvider(primary, _make_local_whisper if s.STT_FALLBACK_LOCAL else None)


__all__ = ["STTProvider", "get_stt_provider", "unload_stt_provider"]
