"""FastAPI 依赖：数据库会话、当前登录用户与管理员校验。"""
from __future__ import annotations

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.database import User
from backend.security import decode_access_token

bearer = HTTPBearer(auto_error=False)


def get_db(request: Request):
    """为单个请求提供 SQLAlchemy 会话，请求结束后自动关闭（不自动提交）。"""
    session = request.app.state.SessionLocal()
    try:
        yield session
    finally:
        session.close()


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db=Depends(get_db),
) -> User:
    """解析 Authorization: Bearer 令牌并返回对应 User。

    缺失令牌、签名失效/过期、用户已被删除三种情况均返回 401，
    前端拦截器收到 401 后会清除本地会话并跳转登录页。
    """
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="请先登录")
    try:
        payload = decode_access_token(credentials.credentials)
    except jwt.PyJWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录状态已失效，请重新登录")
    user = db.query(User).filter_by(username=payload.get("sub")).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户不存在")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    """管理操作守卫：训练模型、切换/删除版本、替换数据等写操作要求 admin 角色。"""
    if user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅管理员可执行此操作")
    return user
