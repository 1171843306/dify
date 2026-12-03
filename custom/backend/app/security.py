"""密码哈希与无状态会话签名（不引入额外依赖）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

PBKDF2_ITERATIONS = 260_000


def hash_password(password: str) -> str:
    """生成 pbkdf2_sha256$迭代次数$盐$摘要 格式的密码哈希。"""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS
    ).hex()
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    """校验密码。支持 pbkdf2 哈希和 plain: 前缀（仅用于演示配置）。"""
    if stored.startswith("plain:"):
        return hmac.compare_digest(password, stored[len("plain:") :])
    try:
        algorithm, iterations, salt, expected = stored.split("$", 3)
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    try:
        rounds = int(iterations)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), rounds
    ).hex()
    return hmac.compare_digest(actual, expected)


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def issue_session(username: str, secret: bytes, ttl_seconds: int) -> str:
    """签发会话 token：base64url(payload).base64url(HMAC-SHA256(payload))。"""
    payload = _b64encode(
        json.dumps(
            {"u": username, "exp": int(time.time()) + ttl_seconds},
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signature = _b64encode(hmac.new(secret, payload.encode("ascii"), hashlib.sha256).digest())
    return f"{payload}.{signature}"


def verify_session(token: str, secret: bytes) -> str | None:
    """校验会话 token，返回用户名；无效或过期返回 None。"""
    try:
        payload, signature = token.split(".", 1)
    except ValueError:
        return None
    expected = _b64encode(hmac.new(secret, payload.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        data = json.loads(_b64decode(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    if int(data.get("exp", 0)) < time.time():
        return None
    username = data.get("u")
    return username if isinstance(username, str) and username else None


class LoginRateLimiter:
    """简单的登录限流：固定窗口内限制每个 IP 的尝试次数。"""

    def __init__(self, limit: int = 10, window_seconds: float = 60.0) -> None:
        self._limit = limit
        self._window = window_seconds
        self._hits: dict[str, list[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        hits = [hit for hit in self._hits.get(key, []) if now - hit < self._window]
        if len(hits) >= self._limit:
            self._hits[key] = hits
            return False
        hits.append(now)
        self._hits[key] = hits
        return True