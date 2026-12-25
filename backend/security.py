"""安全基础：口令哈希与 JWT 签发/校验。

口令采用 PBKDF2-HMAC-SHA256（随机 16 字节盐，18 万次迭代），
存储格式为 "迭代次数$盐$摘要"（URL 安全 Base64），校验时用常量时间比较防时序攻击。
令牌为 HS256 签名的 JWT，载荷含 sub（用户名）、role 与 12 小时过期时间。
SECRET_KEY 可用环境变量 CHURN_SECRET_KEY 覆盖，默认值仅适合本地演示。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt

SECRET_KEY = os.getenv("CHURN_SECRET_KEY", "local-churn-defense-secret-change-in-production")
ALGORITHM = "HS256"
ITERATIONS = 180_000


def hash_password(password: str) -> str:
    """生成可入库的口令摘要字符串（每次调用因随机盐而不同）。"""
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    encode = lambda value: base64.urlsafe_b64encode(value).decode().rstrip("=")
    return f"{ITERATIONS}${encode(salt)}${encode(digest)}"


def verify_password(password: str, stored: str) -> bool:
    """按存储串中的迭代次数与盐重算摘要，并用 compare_digest 常量时间比较。

    格式非法时返回 False 而不抛异常，调用方无需额外捕获。
    """
    try:
        iterations, salt_text, digest_text = stored.split("$", 2)
        decode = lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), decode(salt_text), int(iterations))
        return hmac.compare_digest(actual, decode(digest_text))
    except (ValueError, TypeError):
        return False


def create_access_token(username: str, role: str) -> str:
    """签发 12 小时有效的访问令牌；role 随令牌下发，前端据此控制管理员按钮显隐。"""
    now = datetime.now(timezone.utc)
    payload = {"sub": username, "role": role, "iat": now, "exp": now + timedelta(hours=12)}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict:
    """校验签名与过期时间并返回载荷；失败抛 jwt.PyJWTError，由依赖层转 401。"""
    return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
