"""API kiểm tra "sức khỏe" hệ thống: backend, PostgreSQL, Redis, worker AI, LiveKit, GPU.

Dùng ở Giai đoạn 0 để biết các thành phần đã chạy chưa. Không bao giờ
làm sập API — thành phần nào lỗi thì báo "error" kèm lý do.
"""

from fastapi import APIRouter
from sqlalchemy import text

from app.core import livekit as lk
from app.core.config import get_settings
from app.core.database import engine
from app.core.queue import job_has_heartbeat, meeting_queue, redis_conn

router = APIRouter(tags=["health"])


def _check_database() -> dict:
    try:
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version()")).scalar_one()
        return {"status": "ok", "detail": version.split(",")[0]}
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "detail": f"{type(e).__name__} — đã chạy 'docker compose up -d' chưa?"}


def _check_redis() -> dict:
    try:
        redis_conn.ping()
        return {"status": "ok", "detail": f"Redis {redis_conn.info('server')['redis_version']}"}
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "detail": f"{type(e).__name__} — đã chạy 'docker compose up -d' chưa?"}


def _check_worker(redis_ok: bool = True) -> dict:
    """Worker AI (nhận dạng + tóm tắt) có đang chạy không. Trước 02/12 trang này không kiểm tra →
    worker tắt mà vẫn báo "mọi thứ chạy", cuộc họp cứ đứng ở "Đang chờ xử lý"."""
    if not redis_ok:  # Redis vừa không trả lời → hỏi lại chỉ mất thêm vài giây chờ, kết quả vẫn là lỗi
        return {"status": "error", "detail": "Không hỏi được Redis nên chưa biết worker có chạy không"}
    try:
        from rq import Worker

        workers = Worker.all(queue=meeting_queue)
        waiting = meeting_queue.count
        if not workers:
            return {
                "status": "error",
                "detail": "Worker AI chưa chạy — trong thư mục backend chạy: python -m app.workers.worker"
                + (f" ({waiting} việc đang chờ)" if waiting else ""),
            }
        busy = [job_id for w in workers if (job_id := w.get_current_job_id())]
        if any(not job_has_heartbeat(redis_conn, job_id) for job_id in busy):
            return {
                "status": "error",
                "detail": "Worker có vẻ đã tắt giữa chừng khi đang xử lý (không còn nhịp tim) — hãy bật lại worker",
            }
        state = f"đang xử lý {len(busy)} việc" if busy else "đang rảnh"
        return {"status": "ok", "detail": f"{len(workers)} worker · {state}" + (f" · {waiting} việc chờ" if waiting else "")}
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "detail": f"Không hỏi được Redis: {type(e).__name__}"}


def _check_livekit() -> dict:
    """Máy chủ phòng họp (LiveKit) có trả lời không — Online Meeting cần nó."""
    try:
        n = lk.get_livekit().room_count()
        return {"status": "ok", "detail": f"{lk.http_base_url()} · {n} phòng đang mở"}
    except Exception as e:  # noqa: BLE001
        hint = (
            "LiveKit Cloud không trả lời: kiểm tra mạng Internet và LIVEKIT_API_KEY / LIVEKIT_API_SECRET trong backend/.env"
            if lk.is_remote()
            else "đã chạy 'docker compose --profile lan up -d' chưa?"
        )
        return {"status": "error", "detail": f"{type(e).__name__} — {hint}"}


def _check_gpu() -> dict:
    """Kiểm tra GPU qua CTranslate2 (thư viện lõi của faster-whisper)."""
    try:
        import ctranslate2

        n = ctranslate2.get_cuda_device_count()
        if n > 0:
            return {"status": "ok", "detail": f"{n} GPU CUDA khả dụng"}
        return {"status": "error", "detail": "Không thấy GPU CUDA"}
    except ImportError:
        return {"status": "not_installed", "detail": "Chưa cài requirements-ai.txt"}


@router.get("/health")
def health() -> dict:
    s = get_settings()
    redis = _check_redis()
    return {
        "app": s.APP_NAME,
        "backend": {"status": "ok"},
        "database": _check_database(),
        "redis": redis,
        "worker": _check_worker(redis["status"] == "ok"),
        "livekit": _check_livekit(),
        "gpu": _check_gpu(),
        "ai_config": {"stt": s.STT_PROVIDER, "whisper_model": s.WHISPER_MODEL, "llm": s.LLM_PROVIDER},
    }
