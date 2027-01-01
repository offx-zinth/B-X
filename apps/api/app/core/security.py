"""Auth crypto: Argon2id primary, PBKDF2 fallback, PyJWT access+refresh with JTI revocation,
RFC 6238 TOTP (2FA/MFA), and API key hashing.
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
import secrets
import struct
import threading
import time
import uuid

import jwt

from .config import settings

_PBKDF2_ITERATIONS = 210_000
_REVOKED_MEM: dict[str, float] = {}

try:
    from argon2 import PasswordHasher as _ArgonHasher
    from argon2.exceptions import VerifyMismatchError as _ArgonMismatch
    _ARGON = _ArgonHasher(time_cost=3, memory_cost=65536, parallelism=4)
except Exception:
    _ARGON = None
    _ArgonMismatch = Exception


def _pbkdf2_hash(p: str) -> str:
    salt = os.urandom(16).hex()
    h = hashlib.pbkdf2_hmac("sha256", p.encode(), bytes.fromhex(salt), _PBKDF2_ITERATIONS).hex()
    return f"$pbkdf2${_PBKDF2_ITERATIONS}${salt}${h}"


def hash_pw(p: str) -> str:
    if _ARGON is not None:
        try:
            return _ARGON.hash(p)
        except Exception:
            pass
    return _pbkdf2_hash(p)


def verify_pw(p: str, h: str) -> bool:
    if not p or not h:
        return False
    if h.startswith("$argon2"):
        if _ARGON is None:
            return False
        try:
            return _ARGON.verify(h, p)
        except _ArgonMismatch:
            return False
        except Exception:
            return False
    if h.startswith("$pbkdf2$"):
        try:
            _, _, iters, salt, want = h.split("$", 4)
            got = hashlib.pbkdf2_hmac("sha256", p.encode(), bytes.fromhex(salt), int(iters)).hex()
            return hmac.compare_digest(got, want)
        except Exception:
            return False
    try:
        salt, want = h.split("$")
        got = hashlib.pbkdf2_hmac("sha256", p.encode(), bytes.fromhex(salt), 100_000).hex()
        return hmac.compare_digest(got, want)
    except Exception:
        return False


def needs_rehash(h: str) -> bool:
    return not h.startswith("$argon2")


def _sign_key() -> str:
    if settings.JWT_ALG.upper() in ("RS256", "ES256", "EDDSA") and settings.JWT_PRIVATE_KEY:
        return settings.JWT_PRIVATE_KEY.replace("\\n", "\n")
    return settings.JWT_SECRET


def _verify_key() -> str:
    if settings.JWT_ALG.upper() in ("RS256", "ES256", "EDDSA"):
        if settings.JWT_PUBLIC_KEY:
            return settings.JWT_PUBLIC_KEY.replace("\\n", "\n")
        if settings.JWT_PRIVATE_KEY:
            return settings.JWT_PRIVATE_KEY.replace("\\n", "\n")
    return settings.JWT_SECRET


def _encode(payload: dict) -> str:
    tok = jwt.encode(payload, _sign_key(), algorithm=settings.JWT_ALG)
    return tok.decode("utf-8") if isinstance(tok, bytes) else tok


def make_access_token(tenant_id: str, user_id: str, email: str, role: str = "Viewer") -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "tenant_id": tenant_id,
        "sub": user_id,
        "email": email,
        "role": role,
        "typ": "access",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": now + timedelta(minutes=settings.JWT_ACCESS_MINUTES),
    }
    return _encode(payload)


def make_token(tenant_id: str, user_id: str, email: str, role: str = "Viewer") -> str:
    """Short-lived access token alias (replaces legacy 12h untyped tokens)."""
    return make_access_token(tenant_id, user_id, email, role=role)


def make_refresh_token(tenant_id: str, user_id: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "tenant_id": tenant_id,
        "sub": user_id,
        "typ": "refresh",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": now + timedelta(days=settings.JWT_REFRESH_DAYS),
    }
    return _encode(payload)


def decode_token(t: str) -> dict:
    return jwt.decode(t, _verify_key(), algorithms=[settings.JWT_ALG])


# ------------------------------------------------------------ Token Revocation

_REDIS_CLIENT = None
_REDIS_URL = ""
_REDIS_LOCK = threading.Lock()


def _redis_client():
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
            _REDIS_CLIENT = redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)
            _REDIS_URL = url
            return _REDIS_CLIENT
        except Exception:
            return None


def revoke_jti(jti: str, exp_ts: float | int | None = None, tenant_id: str = "global") -> None:
    if not jti:
        return
    now = time.time()
    ttl = max(60, int((float(exp_ts) if exp_ts else now + 86400) - now))
    _REVOKED_MEM[jti] = now + ttl
    # Prune expired in-memory entries opportunistically
    if len(_REVOKED_MEM) > 5000:
        for k in [k for k, v in _REVOKED_MEM.items() if v < now]:
            _REVOKED_MEM.pop(k, None)
    r = _redis_client()
    if r is not None:
        try:
            r.setex(f"bx:revoked:{jti}", ttl, "1")
        except Exception:
            pass
    try:
        from . import store as _store
        _store.insert("revoked_tokens", {"tenant_id": tenant_id or "global"}, {
            "id": jti,
            "exp": now + ttl,
            "revoked_at": datetime.now(timezone.utc).isoformat(),
        })
    except Exception:
        pass


def is_jti_revoked(jti: str, tenant_id: str = "global") -> bool:
    if not jti:
        return False
    now = time.time()
    exp = _REVOKED_MEM.get(jti)
    if exp is not None:
        if exp >= now:
            return True
        _REVOKED_MEM.pop(jti, None)
    r = _redis_client()
    if r is not None:
        try:
            if r.get(f"bx:revoked:{jti}"):
                _REVOKED_MEM[jti] = now + 3600
                return True
        except Exception:
            pass
    try:
        from . import store as _store
        rec = _store.get("revoked_tokens", {"tenant_id": tenant_id or "global"}, jti)
        if rec and float(rec.get("exp", 0)) >= now:
            _REVOKED_MEM[jti] = float(rec["exp"])
            return True
    except Exception:
        pass
    return False


# ------------------------------------------------------------ API Keys

def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key(env: str = "live") -> tuple[str, str, str]:
    """Return (plaintext_key_shown_once, sha256_hash, display_prefix)."""
    raw = f"bxk_{env}_{secrets.token_urlsafe(28)}"
    return raw, hash_api_key(raw), raw[:14] + "…"


# ------------------------------------------------------------ RFC 6238 TOTP (2FA/MFA)

def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _totp_at(secret_b32: str, counter: int) -> str:
    pad = "=" * ((8 - len(secret_b32) % 8) % 8)
    key = base64.b32decode((secret_b32 + pad).upper())
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def verify_totp(secret_b32: str, code: str, window: int = 1) -> bool:
    clean = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(clean) != 6 or not secret_b32:
        return False
    step = int(time.time() // 30)
    try:
        for delta in range(-window, window + 1):
            if hmac.compare_digest(_totp_at(secret_b32, step + delta), clean):
                return True
    except Exception:
        return False
    return False


def totp_provisioning_uri(secret_b32: str, email: str, issuer: str = "B-X Nexus") -> str:
    from urllib.parse import quote
    return f"otpauth://totp/{quote(issuer)}:{quote(email)}?secret={secret_b32}&issuer={quote(issuer)}&digits=6&period=30"
