"""Nói chuyện với LiveKit — máy chủ phòng họp (WebRTC) của "Online Meeting".

LiveKit là một SFU (Selective Forwarding Unit): mỗi người gửi hình / tiếng của mình lên máy
chủ MỘT lần, máy chủ chuyển tiếp cho những người còn lại. (Nếu ai cũng gửi thẳng cho từng
người khác — kiểu "mesh" — thì 6 người cần 30 luồng, máy yếu không chịu nổi.)

Backend MeetFlow KHÔNG xử lý hình / tiếng. Nó chỉ làm 2 việc:

1. CẤP VÉ (token) cho trình duyệt vào phòng. Vé là một JWT ký bằng khóa bí mật mà chỉ
   backend và LiveKit biết → LiveKit tin "người cầm vé này là user 12, được vào phòng abc"
   mà không cần hỏi lại backend. Nhờ vậy quyền vào phòng do MeetFlow quyết định (phải đăng
   nhập, phải là thành viên nhóm).

2. QUẢN LÝ PHÒNG qua API của LiveKit (tạo phòng, xóa phòng = mời mọi người ra, đếm người,
   ghi "đang ghi âm" vào thông tin phòng). API này theo chuẩn Twirp: gửi POST kèm JSON.
"""

import json
import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
import jwt

from app.core.config import get_settings

log = logging.getLogger(__name__)

JOIN_TOKEN_TTL = timedelta(hours=12)  # vé chỉ được kiểm tra lúc kết nối (và khi tự kết nối lại)
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class LiveKitError(Exception):
    """Không gọi được LiveKit (chưa bật Docker, sai khóa, mất mạng tới LiveKit Cloud...)."""


def http_base_url(raw: str | None = None) -> str:
    """Đổi địa chỉ cấu hình (`wss://...` của LiveKit Cloud hoặc `http://localhost:7880`) sang HTTP(S)
    để backend gọi Twirp API."""
    u = (raw if raw is not None else get_settings().LIVEKIT_URL).strip().rstrip("/")
    if u.startswith("wss://"):
        return "https://" + u[len("wss://") :]
    if u.startswith("ws://"):
        return "http://" + u[len("ws://") :]
    return u


def browser_livekit_url(raw: str | None = None) -> str | None:
    """Địa chỉ WebSocket của LiveKit trả cho trình duyệt khi vào phòng:
    - LiveKit chạy trên máy (`localhost` / `127.0.0.1`) → trả `None` để trình duyệt đi qua địa chỉ
      đang mở web (`/rtc` do Vite chuyển tiếp, dùng được cho cả máy khác trong mạng LAN).
    - LiveKit Cloud (`wss://xxx.livekit.cloud`) → trả nguyên địa chỉ `wss://...` để trình duyệt kết nối thẳng.
    """
    u = (raw if raw is not None else get_settings().LIVEKIT_URL).strip().rstrip("/")
    if not u:
        return None
    host = (urlsplit(u).hostname or "").lower()
    if not host or host in _LOCAL_HOSTS:
        return None
    if u.startswith("https://"):
        return "wss://" + u[len("https://") :]
    if u.startswith("http://"):
        return "ws://" + u[len("http://") :]
    return u


def is_remote() -> bool:
    """LiveKit chạy ở nơi khác (LiveKit Cloud, khi mở web qua Internet) chứ không phải Docker trên máy này.
    Dùng để chọn câu báo lỗi: bảo người dùng "mở Docker Desktop" lúc đang dùng LiveKit Cloud là sai."""
    return browser_livekit_url() is not None


def _sign(claims: dict[str, Any], ttl: timedelta) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {"iss": s.LIVEKIT_API_KEY, "nbf": now - timedelta(seconds=10), "exp": now + ttl, **claims}
    return jwt.encode(payload, s.LIVEKIT_API_SECRET, algorithm="HS256")


def create_join_token(room: str, user_id: int, display_name: str) -> str:
    """Vé cho MỘT người vào MỘT phòng: được gửi mic / cam / màn hình và nhận của người khác."""
    return _sign(
        {
            "sub": str(user_id),  # "identity" trong LiveKit = id tài khoản MeetFlow
            "name": display_name,
            "video": {
                "roomJoin": True,
                "room": room,
                "canPublish": True,
                "canSubscribe": True,
                "canPublishData": False,  # không có chat
                # Giơ tay ✋: mỗi người tự đặt thuộc tính `hand` của CHÍNH mình (participant attributes).
                # Không ảnh hưởng bản ghi: tên người nói lấy từ tài khoản ở backend, không lấy tên trong LiveKit.
                "canUpdateOwnMetadata": True,
            },
        },
        JOIN_TOKEN_TTL,
    )


class LiveKitAPI:
    """Các lệnh quản lý phòng mà backend cần. Test thay lớp này bằng bản giả (không cần Docker)."""

    def __init__(self) -> None:
        self._client: httpx.Client | None = None
        self._lock = threading.Lock()
        self._in_flight: dict[int, int] = {}
        self._retiring: dict[int, httpx.Client] = {}

    @staticmethod
    def _build_client() -> httpx.Client:
        return httpx.Client(
            timeout=10.0,
            limits=httpx.Limits(
                max_keepalive_connections=5,
                max_connections=10,
                keepalive_expiry=60.0,
            ),
        )

    def _get_client(self) -> httpx.Client:
        client = self._client
        if client is None or client.is_closed:
            with self._lock:
                if self._client is None or self._client.is_closed:
                    self._client = self._build_client()
                client = self._client
        return client

    def _acquire_client(self) -> httpx.Client:
        with self._lock:
            if self._client is None or self._client.is_closed:
                self._client = self._build_client()
            client = self._client
            cid = id(client)
            self._in_flight[cid] = self._in_flight.get(cid, 0) + 1
            return client

    def _release_client(self, client: httpx.Client) -> None:
        to_close: httpx.Client | None = None
        with self._lock:
            cid = id(client)
            remaining = self._in_flight.get(cid, 0) - 1
            if remaining > 0:
                self._in_flight[cid] = remaining
            else:
                self._in_flight.pop(cid, None)
                to_close = self._retiring.pop(cid, None)
        if to_close is not None:
            try:
                to_close.close()
            except Exception:
                pass

    def _reset_client(self, failed_client: httpx.Client) -> httpx.Client:
        # Chỉ đóng failed_client ngay nếu không còn luồng nào đang gọi trên nó; nếu còn luồng khác
        # đang giữ (in_flight > 0) thì hoãn đóng tới khi luồng cuối cùng rời khỏi _call() để tránh
        # RuntimeError ("client has been closed") ở luồng song song.
        close_now = False
        with self._lock:
            if self._client is failed_client:
                self._client = None
            if self._client is None or self._client.is_closed:
                self._client = self._build_client()
            new_client = self._client
            cid = id(failed_client)
            if self._in_flight.get(cid, 0) > 0:
                self._retiring[cid] = failed_client
            else:
                self._retiring.pop(cid, None)
                close_now = True
        if close_now:
            try:
                failed_client.close()
            except Exception:
                pass
        return new_client

    def close(self) -> None:
        to_close: httpx.Client | None = None
        with self._lock:
            client, self._client = self._client, None
            if client is not None:
                cid = id(client)
                if self._in_flight.get(cid, 0) > 0:
                    self._retiring[cid] = client
                else:
                    self._retiring.pop(cid, None)
                    to_close = client
        if to_close is not None:
            try:
                to_close.close()
            except Exception:
                pass

    def _call(
        self,
        method: str,
        body: dict[str, Any],
        room: str | None = None,
        *,
        retry: bool = True,
    ) -> dict[str, Any]:
        grant: dict[str, Any] = {"roomCreate": True, "roomList": True, "roomAdmin": True}
        if room:
            grant["room"] = room
        token = _sign({"sub": "meetflow-backend", "video": grant}, timedelta(minutes=5))
        base = http_base_url()
        url = f"{base}/twirp/livekit.RoomService/{method}"
        headers = {"Authorization": f"Bearer {token}"}
        client = self._acquire_client()
        retry_err: Exception | None = None
        try:
            r = client.post(url, json=body, headers=headers)
        except (httpx.TransportError, RuntimeError) as e:
            self._reset_client(client)
            retry_err = e
        except httpx.HTTPError as e:
            raise LiveKitError(f"Không kết nối được LiveKit ở {base}: {e}") from e
        finally:
            self._release_client(client)

        if retry_err is not None:
            if not retry:
                raise LiveKitError(f"Không kết nối được LiveKit ở {base}: {retry_err}") from retry_err
            log.debug("Kết nối LiveKit (%s) bị ngắt (%s), tạo lại kết nối và thử lại 1 lần", method, retry_err)
            retry_client = self._acquire_client()
            try:
                r = retry_client.post(url, json=body, headers=headers)
            except (httpx.HTTPError, RuntimeError) as e2:
                raise LiveKitError(f"Không kết nối được LiveKit ở {base}: {e2}") from e2
            finally:
                self._release_client(retry_client)
        if r.status_code == 404 and method != "CreateRoom":
            return {"not_found": True}  # phòng đã bị LiveKit đóng
        if r.status_code >= 400:
            raise LiveKitError(f"LiveKit từ chối {method}: HTTP {r.status_code} {r.text[:200]}")
        return r.json() if r.content else {}

    def create_room(self, name: str, metadata: dict[str, Any]) -> None:
        s = get_settings()
        self._call(
            "CreateRoom",
            {
                "name": name,
                "max_participants": s.ROOM_MAX_PARTICIPANTS,
                "empty_timeout": 600,
                "departure_timeout": max(300, s.ROOM_EMPTY_CLOSE_SEC + 120),
                "metadata": json.dumps(metadata),
            },
        )

    def room_count(self) -> int:
        """Số phòng đang mở — dùng cho trang Trạng thái hệ thống để biết LiveKit còn trả lời không."""
        data = self._call("ListRooms", {}, retry=False)
        return len(data.get("rooms") or [])

    def delete_room(self, name: str) -> None:
        """Đóng phòng: mọi người đang ở trong bị ngắt kết nối ("Kết thúc cho mọi người")."""
        self._call("DeleteRoom", {"room": name})

    def participant_ids(self, name: str) -> list[int] | None:
        """Id tài khoản của những người đang ở trong phòng, XẾP THEO THỨ TỰ VÀO PHÒNG (ai vào trước
        đứng trước — dùng để chọn chủ phòng mới). None = LiveKit không còn phòng này."""
        data = self._call("ListParticipants", {"room": name}, room=name)
        if data.get("not_found"):
            return None
        people: list[tuple[int, int]] = []  # (thời điểm vào phòng, id tài khoản)
        for p in data.get("participants") or []:
            try:
                people.append((int(p.get("joined_at") or 0), int(p.get("identity", ""))))
            except ValueError:
                continue
        return [uid for _, uid in sorted(people)]

    def set_metadata(self, name: str, metadata: dict[str, Any]) -> None:
        """Ghi trạng thái ghi âm vào thông tin phòng → LiveKit báo ngay cho mọi trình duyệt trong phòng."""
        self._call("UpdateRoomMetadata", {"room": name, "metadata": json.dumps(metadata)}, room=name)

    def remove_participant(self, room_name: str, identity: str) -> None:
        """Đuổi một người khỏi phòng LiveKit ngay lập tức (ngắt kết nối WebRTC).

        Bỏ qua êm khi LiveKit chưa cấu hình / bị tắt, hoặc phòng/người tham gia không tồn tại (404),
        và chỉ ghi log cảnh báo nếu gặp lỗi mạng/máy chủ để không làm sập luồng chính.
        """
        s = get_settings()
        if not http_base_url(s.LIVEKIT_URL) or not s.LIVEKIT_API_KEY.strip() or not s.LIVEKIT_API_SECRET.strip():
            return
        try:
            self._call(
                "RemoveParticipant",
                {"room": room_name, "identity": str(identity)},
                room=room_name,
            )
        except LiveKitError as e:
            log.warning(
                "Không đuổi được người dùng %s khỏi phòng LiveKit %s: %s",
                identity,
                room_name,
                e,
            )


_api: LiveKitAPI | None = None
_api_lock = threading.Lock()


def get_livekit() -> LiveKitAPI:
    global _api
    if _api is None:
        with _api_lock:
            if _api is None:
                _api = LiveKitAPI()
    return _api


def remove_participant(room_name: str, identity: str) -> None:
    """Helper an toàn gọi RoomService.RemoveParticipant qua client LiveKit hiện tại."""
    try:
        get_livekit().remove_participant(room_name, str(identity))
    except LiveKitError as e:
        log.warning(
            "Không đuổi được người dùng %s khỏi phòng LiveKit %s: %s",
            identity,
            room_name,
            e,
        )
    except Exception as e:
        log.warning(
            "Lỗi không mong muốn khi đuổi người dùng %s khỏi phòng LiveKit %s: %s",
            identity,
            room_name,
            e,
        )
