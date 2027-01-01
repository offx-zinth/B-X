"""Per-tenant & per-IP rate limiting (Redis-backed, in-memory fallback) + HTTP middleware.

Enforces:
- Strict IP-based brute-force protection on /auth/login, /auth/signup, /auth/password-reset*, /integrations/webhook/*
- Per-tenant LLM rate budgets via `allow(tenant_id)` (used by both /ai/ask and /ai/ask/stream)
"""
from __future__ import annotations

import os
import threading
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

_MEM: dict[str, list[float]] = {}
_REDIS_CLIENT = None
_REDIS_URL = ""
_REDIS_LOCK = threading.Lock()
LIMIT = 60  # LLM calls per minute per tenant
WINDOW = 60.0

# Endpoint-specific HTTP rate limits: (path_prefix, requests_per_minute)
HTTP_LIMITS: list[tuple[str, int]] = [
    ("/auth/verify-email/request", 5),
    ("/api/v1/auth/verify-email/request", 5),
    ("/auth/invites", 5),
    ("/api/v1/auth/invites", 5),
    ("/auth/login", 20),
    ("/api/v1/auth/login", 20),
    ("/auth/signup", 10),
    ("/api/v1/auth/signup", 10),
    ("/auth/password-reset", 10),
    ("/api/v1/auth/password-reset", 10),
    ("/integrations/webhook/", 120),
    ("/api/v1/integrations/webhook/", 120),
]


def _redis():
    global _REDIS_CLIENT, _REDIS_URL
    url = os.environ.get("REDIS_URL", "")
    if not url:
        return None
    if _REDIS_CLIENT is not None and _REDIS_URL == url:
        return _REDIS_CLIENT
    with _REDIS_LOCK:
        if _REDIS_CLIENT is not None and _REDIS_URL == url:
            return _REDIS_CLIENT
        try:
            import redis
            _REDIS_CLIENT = redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=2)
            _REDIS_URL = url
            return _REDIS_CLIENT
        except Exception:
            return None


def allow(bucket_key: str, limit: int = LIMIT, window: float = WINDOW) -> bool:
    r = _redis()
    now = time.time()
    if r is not None:
        try:
            key = f"xray:bucket:{bucket_key}"
            member = f"{now}:{uuid.uuid4().hex}"
            _SCRIPT = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
redis.call('ZADD', key, now, member)
local count = redis.call('ZCARD', key)
redis.call('EXPIRE', key, math.ceil(window) + 5)
if count > limit then
  return 0
else
  return 1
end
"""
            try:
                res = r.eval(_SCRIPT, 1, key, now, window, limit, member)
                return int(res) == 1
            except Exception:
                pipe = r.pipeline(transaction=True)
                pipe.zremrangebyscore(key, 0, now - window)
                pipe.zadd(key, {member: now})
                pipe.zcard(key)
                pipe.expire(key, int(window) + 5)
                _, _, count, _ = pipe.execute()
                return int(count) <= limit
        except Exception:
            pass
    buf = _MEM.setdefault(bucket_key, [])
    while buf and buf[0] <= now - window:
        buf.pop(0)
    if len(buf) >= limit:
        return False
    buf.append(now)
    return True


def reset_local() -> None:
    _MEM.clear()


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Enforces sliding-window HTTP rate limits across auth, webhook, and API routes."""

    async def dispatch(self, request: Request, call_next):
        if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("XRAY_ENFORCE_RATELIMIT") != "1":
            return await call_next(request)
        path = request.url.path
        if path in ("/health", "/ready", "/api/v1/health"):
            return await call_next(request)
        if os.environ.get("TRUST_PROXY") == "1":
            ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (request.client.host if request.client else "local")
        else:
            ip = request.client.host if request.client else "local"
        limit = 300
        bucket = f"http:global:{ip}"
        for prefix, lim in HTTP_LIMITS:
            if path.startswith(prefix):
                limit = lim
                bucket = f"http:{prefix}:{ip}"
                break
        if not allow(bucket, limit=limit, window=60.0):
            return JSONResponse({"detail": "rate limit exceeded — retry shortly"}, status_code=429, headers={"Retry-After": "60"})
        return await call_next(request)
