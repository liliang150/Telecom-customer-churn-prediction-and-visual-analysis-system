from __future__ import annotations

import re
import time
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func

from backend.database import User
from backend.dependencies import get_current_user, get_db
from backend.schemas import LoginRequest, PasswordChangeRequest, RegisterRequest, success
from backend.security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["认证"])

ATTEMPT_LIMIT = 5
ATTEMPT_WINDOW = 60
_attempts: dict[tuple[str, str], list[float]] = {}
_attempts_lock = Lock()
_DUMMY_HASH = hash_password("timing-equalizer")


def _attempt_key(request: Request, username: str) -> tuple[str, str]:
    host = request.client.host if request.client else "unknown"
    return host, username.strip().lower()


def _wait_seconds(key: tuple[str, str], now: float) -> int:
    attempts = _attempts.get(key)
    if not attempts:
        return 0
    attempts[:] = [stamp for stamp in attempts if now - stamp < ATTEMPT_WINDOW]
    if len(attempts) < ATTEMPT_LIMIT:
        return 0
    return max(1, int(ATTEMPT_WINDOW - (now - attempts[0])) + 1)


def _too_many(seconds: int) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=f"登录失败次数过多，请 {seconds} 秒后再试",
        headers={"Retry-After": str(seconds)},
    )


@router.post("/login")
def login(payload: LoginRequest, request: Request, db=Depends(get_db)):
    username = payload.username.strip()
    key = _attempt_key(request, username)
    now = time.monotonic()
    with _attempts_lock:
        wait = _wait_seconds(key, now)
    if wait:
        raise _too_many(wait)
    user = db.query(User).filter(User.username == username).first()
    if user is None:
        verify_password(payload.password, _DUMMY_HASH)
        valid = False
    else:
        valid = verify_password(payload.password, user.password_hash)
    if not valid:
        with _attempts_lock:
            attempts = _attempts.setdefault(key, [])
            attempts.append(now)
            wait = _wait_seconds(key, now)
        if wait:
            raise _too_many(wait)
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    with _attempts_lock:
        _attempts.pop(key, None)
    return success(
        {
            "access_token": create_access_token(user.username, user.role),
            "token_type": "bearer",
            "username": user.username,
            "role": user.role,
        }
    )


@router.post("/register")
def register(payload: RegisterRequest, db=Depends(get_db)):
    username = payload.username.strip()
    if len(username) < 3:
        raise HTTPException(status_code=400, detail="用户名至少 3 个字符")
    if not re.fullmatch(r"[A-Za-z0-9_\u4e00-\u9fa5-]+", username):
        raise HTTPException(status_code=400, detail="用户名只能包含中文、字母、数字、下划线或短横线")
    if db.query(User).filter(func.lower(User.username) == username.lower()).first():
        raise HTTPException(status_code=409, detail="用户名已存在")
    user = User(username=username, password_hash=hash_password(payload.password), role="viewer")
    db.add(user)
    db.commit()
    db.refresh(user)
    return success(
        {
            "access_token": create_access_token(user.username, user.role),
            "token_type": "bearer",
            "username": user.username,
            "role": user.role,
        }
    )


@router.post("/password")
def change_password(payload: PasswordChangeRequest, user=Depends(get_current_user), db=Depends(get_db)):
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="当前密码不正确")
    if payload.current_password == payload.new_password:
        raise HTTPException(status_code=400, detail="新密码不能与当前密码相同")
    user.password_hash = hash_password(payload.new_password)
    db.commit()
    return success({"updated": True})
