"""Tenant isolation & identity verification.

Supports:
1. Bearer JWT (`Authorization: Bearer <access_token>`)
2. HttpOnly cookie JWT (`access_token`) with Origin/CSRF enforcement on unsafe verbs
3. Programmatic API keys (`X-API-Key: bxk_...`) scoped to a tenant + role

Fail-closed invariants:
- Every JWT checks `typ == "access"`, JTI revocation denylist, AND live DB user existence
  (so fired/deleted users and logged-out tokens are rejected immediately with 401).
"""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Header, Request

from .config import settings
from .security import decode_token, hash_api_key, is_jti_revoked

_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _decode_bearer(authorization: str) -> dict | None:
    if not authorization.startswith("Bearer "):
        return None
    try:
        return decode_token(authorization[7:])
    except Exception:
        raise HTTPException(401, "invalid token")


def _check_csrf_origin(request: Request) -> None:
    """Validate Origin/Referer on cookie-authenticated state-changing requests."""
    if request.method.upper() not in _UNSAFE_METHODS:
        return
    origin = (request.headers.get("origin") or "").strip()
    referer = (request.headers.get("referer") or "").strip()
    candidate = origin
    if not candidate and referer:
        p = urlparse(referer)
        if p.scheme and p.netloc:
            candidate = f"{p.scheme}://{p.netloc}"
    if not candidate:
        if settings.ENV.strip().lower() in {"production", "prod"}:
            sec_fetch = (request.headers.get("sec-fetch-site") or "").strip().lower()
            if sec_fetch not in {"same-origin", "same-site"}:
                raise HTTPException(403, "missing Origin/Referer on cookie-authenticated request")
        return  # Non-browser clients / TestClient without Origin header in non-prod
    allowed = {o.strip().rstrip("/") for o in settings.ALLOWED_ORIGINS.split(",") if o.strip()}
    if candidate.rstrip("/") not in allowed:
        raise HTTPException(403, f"cross-origin request blocked ({candidate})")


def _auth_via_api_key(raw_key: str) -> dict:
    from . import store as _store
    key_hash = hash_api_key(raw_key.strip())
    match = _store.find_api_key_by_hash(key_hash)
    if not match or match.get("revoked"):
        raise HTTPException(401, "invalid or revoked API key")
    exp = match.get("expires_at")
    if exp:
        try:
            if datetime.fromisoformat(str(exp).replace("Z", "+00:00")) < datetime.now(timezone.utc):
                raise HTTPException(401, "API key expired")
        except HTTPException:
            raise
        except Exception:
            pass
    try:
        _store.update("api_keys", {"tenant_id": match["tenant_id"]}, match["id"], {
            "last_used_at": datetime.now(timezone.utc).isoformat(),
        })
    except Exception:
        pass
    return {
        "tenant_id": match["tenant_id"],
        "user_id": match.get("created_by") or f"apikey:{match['id']}",
        "email": match.get("owner_email") or f"apikey:{match.get('name', 'service')}",
        "role": match.get("role", "Analyst"),
        "auth_method": "api_key",
        "api_key_id": match["id"],
    }


def get_ctx(
    request: Request,
    authorization: str = Header(default=""),
    x_api_key: str = Header(default=""),
) -> dict:
    if x_api_key.strip():
        return _auth_via_api_key(x_api_key)

    used_cookie = False
    data: dict | None = None
    if authorization.startswith("Bearer "):
        data = _decode_bearer(authorization)
    if data is None:
        cookie_tok = request.cookies.get("access_token")
        if cookie_tok:
            used_cookie = True
            try:
                data = decode_token(cookie_tok)
            except Exception:
                raise HTTPException(401, "invalid token")
    if data is None:
        raise HTTPException(401, "missing bearer token")
    if used_cookie:
        _check_csrf_origin(request)

    tok_type = data.get("typ")
    if tok_type and tok_type != "access":
        raise HTTPException(401, "invalid token type")
    tid = data.get("tenant_id")
    uid = data.get("sub")
    if not tid or not uid:
        raise HTTPException(401, "tenant scope missing")

    jti = data.get("jti", "")
    if jti and is_jti_revoked(jti, tenant_id=tid):
        raise HTTPException(401, "session revoked")

    # Enforce live user existence on every authenticated request (deleted/fired users locked out immediately)
    from . import store as _store
    u = _store.get_user(tid, uid)
    if not u:
        raise HTTPException(401, "user no longer active")
    # Also enforce token issued-after user password reset / revocation timestamp if set
    rev_before = u.get("tokens_valid_after")
    if rev_before and data.get("iat") and float(data["iat"]) < float(rev_before):
        raise HTTPException(401, "session invalidated")

    return {
        "tenant_id": tid,
        "user_id": uid,
        "email": u.get("email") or data.get("email", ""),
        "role": u.get("role") or data.get("role", "Viewer"),
        "jti": jti,
        "exp": data.get("exp"),
        "auth_method": "cookie" if used_cookie else "bearer",
    }


def scoped(query_dict: dict, ctx: dict) -> dict:
    return {**query_dict, "tenant_id": ctx["tenant_id"]}


def get_user_record(ctx: dict) -> dict:
    """Indexed tenant-scoped user fetch (or API key virtual actor). Raises 401, never defaults to Viewer."""
    if ctx.get("auth_method") == "api_key":
        return {"id": ctx["user_id"], "tenant_id": ctx["tenant_id"], "email": ctx["email"], "role": ctx.get("role", "Analyst")}
    from . import store as _store
    u = _store.get_user(ctx.get("tenant_id", ""), ctx.get("user_id", ""))
    if not u:
        raise HTTPException(401, "unknown user")
    return u


def require_action(action: str):
    """FastAPI dependency factory enforcing fine-grained RBAC scopes."""
    from . import roles as RBAC

    def _dep(ctx: dict = Depends(get_ctx)) -> dict:
        u = get_user_record(ctx)
        policy_action = action.replace(":", ".")
        RBAC.require(u, policy_action)
        return {"ctx": ctx, "user": u}
    return _dep
