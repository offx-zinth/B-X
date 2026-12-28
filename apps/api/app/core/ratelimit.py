"""Per-tenant token bucket (Redis-backed, in-memory fallback).

Enforces LLM token/rate budgets per tenant_id with automatic fallback:
over-budget callers get deterministic answers instead of 429s for reads.
"""
from __future__ import annotations
import time

_MEM: dict[str, list[float]] = {}
LIMIT = 60  # LLM calls per minute per tenant
WINDOW = 60.0


def _redis():
    import os
    url = os.environ.get("REDIS_URL", "")
    if not url:
        return None
    try:
        import redis
        return redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=2)
    except Exception:
        return None


def allow(tenant_id: str, limit: int = LIMIT) -> bool:
    r = _redis()
    now = time.time()
    if r is not None:
        try:
            import uuid as _uuid
            key = f"xray:bucket:{tenant_id}"
            member = f"{now}:{_uuid.uuid4().hex}"
            # Atomic sliding window: prune, add unique member, count, expire
            # in one Lua script so concurrent requests cannot both observe
            # count < limit before either inserts.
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
                res = r.eval(_SCRIPT, 1, key, now, WINDOW, limit, member)
                return int(res) == 1
            except Exception:
                # Redis without EVAL (proxy/cluster): single transactional
                # round-trip with unique member is still race-safer than the
                # old zcard-then-zadd split.
                pipe = r.pipeline(transaction=True)
                pipe.zremrangebyscore(key, 0, now - WINDOW)
                pipe.zadd(key, {member: now})
                pipe.zcard(key)
                pipe.expire(key, int(WINDOW) + 5)
                _, _, count, _ = pipe.execute()
                return int(count) <= limit
        except Exception:
            pass
    buf = _MEM.setdefault(tenant_id, [])
    while buf and buf[0] <= now - WINDOW:
        buf.pop(0)
    if len(buf) >= limit:
        return False
    buf.append(now)
    return True
