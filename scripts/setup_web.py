"""Chuẩn bị mở MeetFlow qua Internet (Phương án B: Ngrok domain cố định + LiveKit Cloud + Google Login).

Giữ nguyên toàn bộ Backend, PostgreSQL, Redis và GPU RTX 3050 chạy trên laptop này;
chỉ mở truy cập web ra Internet bằng Ngrok và chuyển luồng hình/tiếng phòng họp sang LiveKit Cloud.

Cách dùng nhanh (hỏi từng bước ngay trên màn hình):
    backend\\.venv\\Scripts\\python scripts\\setup_web.py

Hoặc truyền thẳng qua tham số:
    backend\\.venv\\Scripts\\python scripts\\setup_web.py --ngrok-domain abc-xyz.ngrok-free.app --livekit-url wss://du-an.livekit.cloud --livekit-key APIxxx --livekit-secret SECRETyyy --google-client-id 123456.apps.googleusercontent.com

Khi nào muốn quay lại chạy mạng LAN nội bộ (vd. hôm bảo vệ khóa luận):
    backend\\.venv\\Scripts\\python scripts\\setup_lan.py
"""

import argparse
import sys
from pathlib import Path

from setup_lan import read_env, update_env

ROOT = Path(__file__).resolve().parents[1]


def clean_ngrok_origin(raw: str) -> str:
    v = raw.strip().rstrip("/")
    if not v:
        return ""
    if not v.startswith(("http://", "https://")):
        v = f"https://{v}"
    return v


def clean_livekit_url(raw: str) -> str:
    v = raw.strip().rstrip("/")
    if not v:
        return ""
    if v.startswith("https://"):
        return "wss://" + v[len("https://") :]
    if not v.startswith(("ws://", "wss://", "http://")):
        v = f"wss://{v}"
    return v


def prompt_if_missing(current: str, label: str, hint: str = "") -> str:
    suffix = f" [hiện tại: {current[:28]}{'…' if len(current) > 28 else ''}]" if current else ""
    if hint:
        print(f"  ({hint})")
    entered = input(f"{label}{suffix}: ").strip()
    return entered if entered else current


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(description="Cấu hình MeetFlow chạy qua Internet (Ngrok + LiveKit Cloud + Google OAuth)")
    ap.add_argument("--ngrok-domain", help="Tên miền Ngrok cố định, vd: my-app.ngrok-free.app")
    ap.add_argument("--livekit-url", help="URL của LiveKit Cloud, vd: wss://my-app.livekit.cloud")
    ap.add_argument("--livekit-key", help="API Key của LiveKit Cloud")
    ap.add_argument("--livekit-secret", help="API Secret của LiveKit Cloud")
    ap.add_argument("--google-client-id", help="OAuth 2.0 Web Client ID của Google (tùy chọn)")
    args = ap.parse_args()

    backend_env = ROOT / "backend" / ".env"
    if not backend_env.exists():
        sys.exit("! Chưa có file backend/.env — hãy copy từ backend/.env.example trước.")

    cur = read_env(backend_env)
    interactive = not any([args.ngrok_domain, args.livekit_url, args.livekit_key, args.livekit_secret, args.google_client_id])

    if interactive:
        print("=== CẤU HÌNH MEETFLOW QUA INTERNET (Nhấn Enter để giữ giá trị hiện tại) ===\n")

    cur_origins = [o.strip() for o in cur.get("CORS_ORIGINS", "").split(",") if o.strip()]
    cur_public = next((o for o in cur_origins if "localhost" not in o and "127.0.0.1" not in o), "")

    raw_domain = args.ngrok_domain if args.ngrok_domain is not None else (
        prompt_if_missing(cur_public, "1. Tên miền Ngrok (vd: ten-cua-ban.ngrok-free.app)") if interactive else cur_public
    )
    public_origin = clean_ngrok_origin(raw_domain)

    cur_lk = cur.get("LIVEKIT_URL", "")
    if "localhost" in cur_lk or "127.0.0.1" in cur_lk:
        cur_lk = ""
    raw_lk_url = args.livekit_url if args.livekit_url is not None else (
        prompt_if_missing(cur_lk, "2. LIVEKIT_URL trên LiveKit Cloud (vd: wss://ten-du-an.livekit.cloud)") if interactive else cur_lk
    )
    lk_url = clean_livekit_url(raw_lk_url)

    lk_key = args.livekit_key if args.livekit_key is not None else (
        prompt_if_missing(cur.get("LIVEKIT_API_KEY", ""), "3. LIVEKIT_API_KEY trên LiveKit Cloud") if interactive else cur.get("LIVEKIT_API_KEY", "")
    )
    lk_secret = args.livekit_secret if args.livekit_secret is not None else (
        prompt_if_missing(cur.get("LIVEKIT_API_SECRET", ""), "4. LIVEKIT_API_SECRET trên LiveKit Cloud") if interactive else cur.get("LIVEKIT_API_SECRET", "")
    )
    google_cid = args.google_client_id if args.google_client_id is not None else (
        prompt_if_missing(
            cur.get("GOOGLE_CLIENT_ID", ""),
            "5. GOOGLE_CLIENT_ID (để trống nếu chưa tạo nút Google)",
            "Lấy ở Google Cloud Console → Credentials → OAuth 2.0 Web Client ID",
        )
        if interactive
        else cur.get("GOOGLE_CLIENT_ID", "")
    )

    updates: dict[str, str] = {}
    origins = ["http://localhost:5173"]
    if public_origin and public_origin not in origins:
        origins.append(public_origin)
    updates["CORS_ORIGINS"] = ",".join(origins)

    if lk_url:
        updates["LIVEKIT_URL"] = lk_url
    if lk_key:
        updates["LIVEKIT_API_KEY"] = lk_key
    if lk_secret:
        updates["LIVEKIT_API_SECRET"] = lk_secret
    if google_cid is not None:
        updates["GOOGLE_CLIENT_ID"] = google_cid.strip()

    update_env(backend_env, updates)

    host_only = public_origin.replace("https://", "").replace("http://", "") if public_origin else "<ten-mien-cua-ban>.ngrok-free.app"
    print("\n✅ Đã cập nhật backend/.env cho chế độ Internet!")
    print(f"   - CORS_ORIGINS     = {updates['CORS_ORIGINS']}")
    print(f"   - LIVEKIT_URL      = {updates.get('LIVEKIT_URL') or cur.get('LIVEKIT_URL')}")
    print(f"   - GOOGLE_CLIENT_ID = {'đã bật' if updates.get('GOOGLE_CLIENT_ID') else 'chưa điền (ẩn nút Google)'}")
    print("\nCách bật hệ thống để gửi link cho mọi người vào họp (PowerShell):")
    print("  1. docker compose up -d postgres redis")
    print("  2. Cửa sổ 1 (Backend):  cd backend; .\\.venv\\Scripts\\uvicorn app.main:app --port 8000")
    print("  3. Cửa sổ 2 (Worker):   cd backend; .\\.venv\\Scripts\\python -m app.workers.worker")
    print("  4. Cửa sổ 3 (Frontend): cd frontend; npm run dev:web")
    print(f"  5. Cửa sổ 4 (Ngrok):    ngrok http --domain={host_only} 5173")
    print(f"\n👉 Link gửi cho nhóm vào họp: https://{host_only}")


if __name__ == "__main__":
    main()
