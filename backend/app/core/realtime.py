"""Realtime: WebSocket + Redis Pub/Sub.

1) ConnectionManager — quản lý các kết nối WebSocket theo "phòng":
   - "board:<id>"     : ai đang mở bảng Kanban
   - "workspace:<id>" : ai đang mở trang nhóm / trang cuộc họp (nhận tiến độ xử lý AI)
   Server gửi sự kiện tới mọi người trong phòng → trình duyệt tự tải lại dữ liệu.

2) Redis Pub/Sub — cầu nối giữa các TIẾN TRÌNH:
   Worker AI chạy ở tiến trình riêng, không chạm được vào danh sách WebSocket
   (nằm trong RAM của tiến trình backend). Nên worker `publish` sự kiện lên kênh
   Redis "meetflow:events"; backend `subscribe` kênh đó và chuyển tiếp tới WebSocket.

       Worker ──publish──► Redis ──subscribe──► Backend ──WebSocket──► Trình duyệt

   Cách này cũng cho phép chạy NHIỀU tiến trình backend sau này (mỗi tiến trình đều nghe Redis).
"""

import asyncio
import contextlib
import json
import logging
from collections import defaultdict

import redis
import redis.asyncio as aioredis
from fastapi import WebSocket

from app.core.config import get_settings

log = logging.getLogger(__name__)

EVENTS_CHANNEL = "meetflow:events"
SEND_TIMEOUT_SEC = 5.0
EVICT_USER_EVENT = "_evict_user"


def board_room(board_id: int) -> str:
    return f"board:{board_id}"


def workspace_room(workspace_id: int) -> str:
    return f"workspace:{workspace_id}"


class ConnectionManager:
    def __init__(self) -> None:
        self.rooms: dict[str, dict[WebSocket, int | None]] = defaultdict(dict)

    def connect(self, room: str, ws: WebSocket, user_id: int | None = None) -> None:
        """Thêm kết nối (đã accept và đã xác thực xong) vào phòng kèm user_id."""
        self.rooms[room][ws] = user_id

    def join(self, room: str, ws: WebSocket, user_id: int | None = None) -> None:
        """Tên gọi tương thích cũ của `connect`."""
        self.connect(room, ws, user_id)

    def disconnect(self, room: str, ws: WebSocket) -> None:
        entries = self.rooms.get(room)
        if entries is not None:
            entries.pop(ws, None)
            if not entries:
                self.rooms.pop(room, None)

    async def evict_user(self, room: str, user_id: int) -> None:
        """Đóng ngay các WebSocket của thành viên bị xóa khỏi nhóm (mã 1008) và gỡ khỏi phòng."""
        entries = self.rooms.get(room)
        if not entries:
            return
        targets = [ws for ws, uid in list(entries.items()) if uid == user_id]
        for ws in targets:
            self.disconnect(room, ws)
        if not targets:
            return
        await asyncio.gather(
            *(asyncio.wait_for(ws.close(code=1008), timeout=SEND_TIMEOUT_SEC) for ws in targets),
            return_exceptions=True,
        )

    async def broadcast(self, room: str, message: dict) -> None:
        sockets = list(self.rooms.get(room, ()))
        if not sockets:
            return
        results = await asyncio.gather(
            *(asyncio.wait_for(ws.send_json(message), timeout=SEND_TIMEOUT_SEC) for ws in sockets),
            return_exceptions=True,
        )
        for ws, r in zip(sockets, results, strict=True):
            if isinstance(r, Exception):  # kết nối đã chết / treo quá hạn → bỏ khỏi phòng
                self.disconnect(room, ws)


manager = ConnectionManager()


# ---------- Phía gửi (dùng được ở cả worker lẫn backend, code đồng bộ) ----------

_sync_redis: redis.Redis | None = None


def publish_event(room: str, message: dict) -> None:
    """Đẩy sự kiện lên Redis. Lỗi Redis không được làm hỏng công việc chính → chỉ ghi log."""
    global _sync_redis
    try:
        if _sync_redis is None:
            _sync_redis = redis.Redis.from_url(get_settings().REDIS_URL, socket_connect_timeout=2)
        _sync_redis.publish(EVENTS_CHANNEL, json.dumps({"room": room, "message": message}))
    except Exception as e:  # noqa: BLE001
        log.warning("Không publish được sự kiện realtime: %s", e)


def publish_evict_user(room: str, user_id: int) -> None:
    """Báo mọi tiến trình backend đóng WebSocket của user bị xóa khỏi nhóm (không phát ra client)."""
    publish_event(room, {"type": EVICT_USER_EVENT, "user_id": user_id})


# ---------- Phía nhận (chạy nền trong backend) ----------


async def redis_listener() -> None:
    """Nghe kênh Redis và chuyển tiếp sự kiện tới WebSocket. Tự kết nối lại nếu Redis mất."""
    while True:
        client: aioredis.Redis | None = None
        pubsub = None
        retry = False
        try:
            client = aioredis.Redis.from_url(get_settings().REDIS_URL)
            pubsub = client.pubsub()
            await pubsub.subscribe(EVENTS_CHANNEL)
            log.info("Đang nghe sự kiện realtime trên Redis")
            async for msg in pubsub.listen():
                if msg.get("type") != "message":
                    continue
                data = json.loads(msg["data"])
                payload = data["message"]
                if isinstance(payload, dict) and payload.get("type") == EVICT_USER_EVENT:
                    uid = payload.get("user_id")
                    if uid is not None:
                        await manager.evict_user(data["room"], int(uid))
                    continue
                await manager.broadcast(data["room"], payload)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("Mất kết nối Redis (%s) — thử lại sau 3 giây", e)
            retry = True
        finally:
            if pubsub is not None:
                with contextlib.suppress(Exception):
                    await pubsub.aclose()
            if client is not None:
                with contextlib.suppress(Exception):
                    await client.aclose()
        if retry:
            await asyncio.sleep(3)
