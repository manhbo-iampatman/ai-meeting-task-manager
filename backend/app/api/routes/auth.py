"""F01–F02: đăng ký, đăng nhập, hồ sơ cá nhân."""

import math

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import DB, CurrentUser
from app.core import google_auth
from app.core.config import get_settings
from app.core.rate_limit import login_limiter
from app.core.realtime import board_room, manager, publish_evict_user, workspace_room
from app.core.security import create_access_token, hash_password, verify_password
from app.models import Board, User, WorkspaceMember
from app.schemas.auth import AuthConfigOut, GoogleLoginIn, LoginIn, MeOut, RegisterIn, TokenOut, UpdateMeIn
from app.schemas.common import UserBrief

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/config", response_model=AuthConfigOut)
def auth_config():
    """Cấu hình đăng nhập công khai cho trình duyệt (Client ID của Google không phải bí mật)."""
    cid = get_settings().GOOGLE_CLIENT_ID.strip()
    return AuthConfigOut(google_client_id=cid or None)


@router.post("/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(data: RegisterIn, db: DB):
    email = data.email.lower()
    if db.scalar(select(User).where(func.lower(User.email) == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Email đã được đăng ký")
    user = User(email=email, password_hash=hash_password(data.password), full_name=data.full_name)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Email đã được đăng ký") from None
    db.refresh(user)
    return TokenOut(
        access_token=create_access_token(user.id, user.password_hash),
        user=UserBrief.model_validate(user),
    )


@router.post("/login", response_model=TokenOut)
def login(data: LoginIn, db: DB, request: Request):
    # Địa chỉ IP thật của người gọi. Đi qua Vite (proxy) thì uvicorn đọc header X-Forwarded-For
    # do Vite gắn vào (chỉ tin header này khi request đến từ chính máy chủ: 127.0.0.1 / ::1).
    ip = request.client.host if request.client else "unknown"
    wait = login_limiter.retry_after(data.email, ip)
    if wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Đăng nhập sai quá nhiều lần. Thử lại sau {math.ceil(wait / 60)} phút.",
            headers={"Retry-After": str(wait)},
        )
    user = db.scalar(select(User).where(func.lower(User.email) == data.email.lower()))
    # Cùng một thông báo cho "sai email" và "sai mật khẩu" → không lộ email nào đã đăng ký
    if user is None or not verify_password(data.password, user.password_hash):
        login_limiter.record_failure(data.email, ip)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email hoặc mật khẩu không đúng")
    login_limiter.record_success(data.email, ip)
    return TokenOut(
        access_token=create_access_token(user.id, user.password_hash),
        user=UserBrief.model_validate(user),
    )


@router.post("/google", response_model=TokenOut)
def google_login(data: GoogleLoginIn, db: DB, background: BackgroundTasks):
    """Đăng nhập / đăng ký 1 chạm bằng tài khoản Google.

    - Email chưa có trong hệ thống → tự tạo tài khoản mới (lấy tên + ảnh đại diện Gmail).
    - Email đã có → đăng nhập chung vào tài khoản đó; nếu tài khoản từng tạo bằng mật khẩu chưa xác minh
      email thì khóa hàng + vô hiệu hóa mật khẩu cũ (`GOOGLE_ONLY_PASSWORD_HASH`) để thu hồi toàn bộ
      JWT/WebSocket cũ (chống chiếm tài khoản từ trước); nếu chưa có ảnh đại diện thì cập nhật thêm,
      nhưng giữ nguyên `full_name` người dùng đã đặt trong MeetFlow.
    """
    cid = get_settings().GOOGLE_CLIENT_ID.strip()
    if not cid:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa bật đăng nhập bằng Google trên máy chủ")
    try:
        if data.access_token:
            info = google_auth.verify_google_access_token(data.access_token, cid)
        else:
            info = google_auth.verify_google_credential(data.credential or "", cid)
    except google_auth.GoogleAuthError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(e)) from e

    user = db.scalar(select(User).where(func.lower(User.email) == info.email))
    if user is None:
        user = User(
            email=info.email,
            password_hash=google_auth.GOOGLE_ONLY_PASSWORD_HASH,
            full_name=info.full_name,
            avatar_url=info.avatar_url,
        )
        db.add(user)
        try:
            db.commit()
            db.refresh(user)
        except IntegrityError:
            db.rollback()
            user = db.scalar(select(User).where(func.lower(User.email) == info.email))
            if user is None:
                raise

    password_revoked = False
    if user.password_hash != google_auth.GOOGLE_ONLY_PASSWORD_HASH or (not user.avatar_url and info.avatar_url):
        locked = db.scalar(
            select(User)
            .where(User.id == user.id)
            .with_for_update(of=User)
            .execution_options(populate_existing=True)
        )
        if locked is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Tài khoản không còn tồn tại")
        user = locked
        changed = False
        if user.password_hash != google_auth.GOOGLE_ONLY_PASSWORD_HASH:
            user.password_hash = google_auth.GOOGLE_ONLY_PASSWORD_HASH
            password_revoked = True
            changed = True
        if not user.avatar_url and info.avatar_url:
            user.avatar_url = info.avatar_url
            changed = True
        if changed:
            db.commit()
            db.refresh(user)

    if password_revoked:
        ws_ids = list(
            db.scalars(select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id)).all()
        )
        board_ids = (
            list(db.scalars(select(Board.id).where(Board.workspace_id.in_(ws_ids))).all()) if ws_ids else []
        )
        rooms: set[str] = {workspace_room(wid) for wid in ws_ids} | {board_room(bid) for bid in board_ids}
        for room_name, entries in list(manager.rooms.items()):
            if user.id in entries.values():
                rooms.add(room_name)
        for room in sorted(rooms):
            publish_evict_user(room, user.id)
            background.add_task(manager.evict_user, room, user.id)

    return TokenOut(
        access_token=create_access_token(user.id, user.password_hash),
        user=UserBrief.model_validate(user),
    )


@router.get("/me", response_model=MeOut)
def me(user: CurrentUser):
    return user


@router.patch("/me", response_model=MeOut)
def update_me(data: UpdateMeIn, user: CurrentUser, db: DB):
    if data.full_name is not None:
        user.full_name = data.full_name
    if data.email_notifications is not None:
        user.email_notifications = data.email_notifications
    if "avatar_url" in data.model_fields_set:
        user.avatar_url = data.avatar_url
    db.commit()
    db.refresh(user)
    return user
