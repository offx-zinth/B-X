"""Enterprise IAM & Authentication router.

Capabilities:
- Multi-tenant signup, login, sliding refresh token rotation, server-side JTI revocation on logout/refresh
- RFC 6238 TOTP 2FA/MFA enrollment & login enforcement
- Password reset token flow (hashed token storage + invalidation of prior sessions via `tokens_valid_after`)
- Email verification workflow
- Scoped programmatic API keys (`bxk_live_...`, shown once, SHA-256 stored)
- Multi-org workspace switcher (`GET/POST /auth/workspaces`, `POST /auth/switch-org`)
- Invite link tokens (`POST /auth/invites`, `POST /auth/invites/accept`) + direct member management
"""
from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from ..core import audit as auditlog
from ..core import roles as RBAC
from ..core.config import settings
from ..core.secret_box import decrypt_secret, encrypt_secret
from ..core.security import (
    decode_token,
    generate_api_key,
    generate_totp_secret,
    hash_pw,
    is_jti_revoked,
    make_access_token,
    make_refresh_token,
    make_token,
    needs_rehash,
    revoke_jti,
    totp_provisioning_uri,
    verify_pw,
    verify_totp,
)
from ..core.store import (
    count as scount,
    delete as sdelete,
    find_user_by_email,
    find_users_by_email,
    get as sget,
    get_by_id_unscoped,
    get_user,
    insert,
    list_all,
    scan,
    update,
)
from ..core.tenant import get_ctx, get_user_record

router = APIRouter(prefix="/auth", tags=["auth"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_dev() -> bool:
    return settings.ENV.strip().lower() not in {"production", "prod"}


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Signup(BaseModel):
    org: str
    email: str
    password: str


class Login(BaseModel):
    email: str
    password: str
    totp_code: str | None = None


class Invite(BaseModel):
    email: str
    password: str
    role: str = "Viewer"


class InviteLinkIn(BaseModel):
    email: str
    role: str = "Viewer"


class InviteAcceptIn(BaseModel):
    token: str
    password: str


class RefreshIn(BaseModel):
    refresh_token: str = ""


class RolePatch(BaseModel):
    role: str


class PasswordResetReq(BaseModel):
    email: str


class PasswordResetConfirm(BaseModel):
    token: str
    new_password: str


class VerifyEmailIn(BaseModel):
    token: str


class MfaCodeIn(BaseModel):
    code: str


class ApiKeyCreateIn(BaseModel):
    name: str
    role: str = "Analyst"
    expires_days: int | None = 90


class WorkspaceCreateIn(BaseModel):
    org: str


class SwitchOrgIn(BaseModel):
    tenant_id: str


def _set_auth_cookies(resp: Response, access: str, refresh: str) -> None:
    secure = settings.COOKIE_SECURE
    extra = {}
    if settings.COOKIE_DOMAIN:
        extra["domain"] = settings.COOKIE_DOMAIN
    resp.set_cookie(
        "access_token",
        access,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=settings.JWT_ACCESS_MINUTES * 60,
        path="/",
        **extra,
    )
    # Path="/" keeps refresh_token HttpOnly & invisible to JS while allowing edge middleware to
    # detect a refreshable session across all app routes without spoofable JS companion cookies.
    resp.set_cookie(
        "refresh_token",
        refresh,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=settings.JWT_REFRESH_DAYS * 86400,
        path="/",
        **extra,
    )


def _clear_auth_cookies(resp: Response) -> None:
    domain = settings.COOKIE_DOMAIN or None
    samesite = getattr(settings, "COOKIE_SAMESITE", "lax")
    resp.delete_cookie(
        "access_token",
        path="/",
        domain=domain,
        secure=settings.COOKIE_SECURE,
        httponly=True,
        samesite=samesite,
    )
    resp.delete_cookie(
        "refresh_token",
        path="/",
        domain=domain,
        secure=settings.COOKIE_SECURE,
        httponly=True,
        samesite=samesite,
    )
    resp.delete_cookie(
        "refresh_token",
        path="/auth",
        domain=domain,
        secure=settings.COOKIE_SECURE,
        httponly=True,
        samesite=samesite,
    )


def _can_switch_to(current_user: dict, target_user: dict) -> bool:
    if target_user.get("tenant_id") == current_user.get("tenant_id"):
        return True
    if not (current_user.get("email_verified") and target_user.get("email_verified")):
        return False
    cur_pw = str(current_user.get("password_hash") or "")
    tgt_pw = str(target_user.get("password_hash") or "")
    return bool(cur_pw and tgt_pw and secrets.compare_digest(cur_pw, tgt_pw))


def _tokens_for(user: dict) -> tuple[str, str, str]:
    role = user.get("role", "Viewer")
    access = make_access_token(user["tenant_id"], user["id"], user["email"], role)
    refresh = make_refresh_token(user["tenant_id"], user["id"])
    legacy = make_token(user["tenant_id"], user["id"], user["email"], role)
    return access, refresh, legacy


def _current_user(ctx: dict) -> dict:
    return get_user_record(ctx)


@router.post("/signup")
def signup(b: Signup, response: Response):
    if not b.org.strip() or not b.email.strip() or len(b.password) < 8:
        raise HTTPException(400, "org/email required, password min 8 chars")
    tid = str(uuid.uuid4())
    uid = str(uuid.uuid4())
    if find_user_by_email(b.email):
        raise HTTPException(409, "email already registered")
    verify_raw = secrets.token_urlsafe(24)
    insert("tenants", {"tenant_id": tid}, {"id": tid, "name": b.org.strip(), "created_at": _now_iso()})
    insert(
        "users",
        {"tenant_id": tid},
        {
            "id": uid,
            "email": b.email.strip(),
            "password_hash": hash_pw(b.password),
            "role": "Owner",
            "mfa_enabled": False,
            "email_verified": False,
            "email_verify_hash": _hash_token(verify_raw),
            "email_verify_expires_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
            "created_at": _now_iso(),
        },
    )
    auditlog.record(
        {"tenant_id": tid, "user_id": uid, "email": b.email.strip()},
        "signup",
        f"tenant:{tid}",
        after={"org": b.org.strip()},
    )
    from ..services import mailer
    mailer.send_verification_email(b.email.strip(), verify_raw, b.org.strip())
    access, refresh, legacy = _tokens_for({"tenant_id": tid, "id": uid, "email": b.email.strip(), "role": "Owner"})
    _set_auth_cookies(response, access, refresh)
    out = {"tenant_id": tid, "token": legacy, "access_token": access, "refresh_token": refresh}
    if _is_dev():
        out["dev_verify_token"] = verify_raw
    return out


@router.post("/login")
def login(b: Login, response: Response):
    u = find_user_by_email(b.email)
    if not u or not verify_pw(b.password, u.get("password_hash", "")):
        raise HTTPException(401, "bad credentials")
    if u.get("mfa_enabled"):
        if not (b.totp_code or "").strip():
            raise HTTPException(403, "MFA verification required (provide 6-digit totp_code)")
        secret = decrypt_secret(str(u.get("mfa_secret") or ""))
        if not verify_totp(secret, b.totp_code or ""):
            raise HTTPException(401, "invalid authenticator code")
    if needs_rehash(u.get("password_hash", "")):
        try:
            update("users", {"tenant_id": u["tenant_id"]}, u["id"], {"password_hash": hash_pw(b.password)})
        except Exception:
            pass
    access, refresh, legacy = _tokens_for(u)
    _set_auth_cookies(response, access, refresh)
    auditlog.record({"tenant_id": u["tenant_id"], "user_id": u["id"], "email": u["email"]}, "auth.login", f"user:{u['id']}")
    return {
        "tenant_id": u["tenant_id"],
        "token": legacy,
        "access_token": access,
        "refresh_token": refresh,
        "role": u.get("role", "Viewer"),
        "mfa_enabled": bool(u.get("mfa_enabled")),
        "email_verified": bool(u.get("email_verified")),
    }


@router.post("/refresh")
def refresh(request: Request, response: Response, body: RefreshIn | None = None):
    raw = request.cookies.get("refresh_token") or ""
    if not raw and body and body.refresh_token:
        raw = body.refresh_token
    if not raw:
        raise HTTPException(401, "missing refresh token")
    try:
        data = decode_token(raw)
    except Exception:
        raise HTTPException(401, "invalid refresh token")
    if data.get("typ") != "refresh":
        raise HTTPException(401, "not a refresh token")
    tid = data.get("tenant_id", "")
    jti = data.get("jti", "")
    if jti and is_jti_revoked(jti, tenant_id=tid):
        raise HTTPException(401, "refresh token already revoked")
    u = get_user(tid, data.get("sub", ""))
    if not u:
        raise HTTPException(401, "unknown user")
    rev_before = u.get("tokens_valid_after")
    if rev_before and data.get("iat") and float(data["iat"]) < float(rev_before):
        raise HTTPException(401, "session invalidated")
    # Single-use refresh rotation: revoke the consumed refresh JTI immediately
    if jti:
        revoke_jti(jti, data.get("exp"), tenant_id=tid)
    access, new_refresh, legacy = _tokens_for(u)
    _set_auth_cookies(response, access, new_refresh)
    return {
        "tenant_id": u["tenant_id"],
        "token": legacy,
        "access_token": access,
        "refresh_token": new_refresh,
    }


@router.post("/logout")
def logout(request: Request, response: Response):
    """Revoke active access + refresh JWTs server-side and clear HttpOnly cookies."""
    candidates = []
    auth_hdr = request.headers.get("authorization") or ""
    if auth_hdr.startswith("Bearer "):
        candidates.append(auth_hdr[7:].strip())
    if request.cookies.get("access_token"):
        candidates.append(request.cookies["access_token"])
    if request.cookies.get("refresh_token"):
        candidates.append(request.cookies["refresh_token"])
    for raw in candidates:
        try:
            data = decode_token(raw)
            if data.get("jti"):
                revoke_jti(data["jti"], data.get("exp"), tenant_id=data.get("tenant_id", "global"))
        except Exception:
            pass
    _clear_auth_cookies(response)
    return {"ok": True}


# ------------------------------------------------------------------ Password Reset & Email Verification

@router.post("/password-reset/request")
def password_reset_request(b: PasswordResetReq):
    u = find_user_by_email(b.email)
    out: dict = {"ok": True, "message": "If an account exists for that email, reset instructions were issued."}
    if not u:
        return out
    raw_token = secrets.token_urlsafe(32)
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    insert(
        "password_resets",
        {"tenant_id": u["tenant_id"]},
        {
            "id": _hash_token(raw_token),
            "user_id": u["id"],
            "email": u["email"],
            "expires_at": expires_at,
            "used": False,
            "created_at": _now_iso(),
        },
    )
    auditlog.record({"tenant_id": u["tenant_id"], "user_id": u["id"], "email": u["email"]}, "auth.password_reset_request", f"user:{u['id']}")
    reset_url = f"{settings.APP_URL}/login?reset_token={raw_token}"
    from ..services import mailer
    mailer.send_password_reset_email(u["email"], reset_url, raw_token)
    if _is_dev():
        out["dev_reset_token"] = raw_token
        out["dev_reset_url"] = reset_url
    return out


@router.post("/password-reset/confirm")
def password_reset_confirm(b: PasswordResetConfirm):
    if len(b.new_password or "") < 8:
        raise HTTPException(400, "password must be at least 8 characters")
    tok_hash = _hash_token((b.token or "").strip())
    rec = get_by_id_unscoped("password_resets", tok_hash)
    if not rec or rec.get("used"):
        raise HTTPException(400, "invalid or already used reset token")
    try:
        if datetime.fromisoformat(str(rec["expires_at"]).replace("Z", "+00:00")) < datetime.now(timezone.utc):
            raise HTTPException(400, "reset token expired")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "invalid reset token expiry")
    tid = rec["tenant_id"]
    uid = rec["user_id"]
    # Update password and invalidate every JWT issued before this timestamp across all org memberships for this email
    cutoff = time.time()
    for acct in find_users_by_email(rec.get("email", "")):
        update(
            "users",
            {"tenant_id": acct["tenant_id"]},
            acct["id"],
            {"password_hash": hash_pw(b.new_password), "tokens_valid_after": cutoff},
        )
    update("password_resets", {"tenant_id": tid}, tok_hash, {"used": True, "used_at": _now_iso()})
    auditlog.record({"tenant_id": tid, "user_id": uid, "email": rec.get("email", "")}, "auth.password_reset_confirm", f"user:{uid}")
    return {"ok": True}


@router.post("/verify-email/request")
def request_email_verify(ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    raw = secrets.token_urlsafe(24)
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
    update("users", ctx, u["id"], {"email_verify_hash": _hash_token(raw), "email_verify_expires_at": expires_at})
    from ..services import mailer
    mail_res = mailer.send_verification_email(u.get("email", ""), raw)
    out = {"ok": True, "message": "Verification email sent." if mail_res.get("sent") else "Verification token generated.", "email_sent": bool(mail_res.get("sent"))}
    if _is_dev():
        out["dev_verify_token"] = raw
    return out


@router.post("/verify-email")
@router.post("/verify-email/confirm")
def verify_email(b: VerifyEmailIn, ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    want = str(u.get("email_verify_hash") or "")
    if not want or not secrets.compare_digest(want, _hash_token((b.token or "").strip())):
        raise HTTPException(400, "invalid verification token")
    exp_raw = u.get("email_verify_expires_at")
    if exp_raw:
        try:
            if datetime.fromisoformat(str(exp_raw).replace("Z", "+00:00")) < datetime.now(timezone.utc):
                raise HTTPException(400, "verification token expired")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(400, "invalid verification token expiry")
    update("users", ctx, u["id"], {
        "email_verified": True,
        "email_verified_at": _now_iso(),
        "email_verify_hash": "",
        "email_verify_expires_at": "",
    })
    auditlog.record(ctx, "auth.email_verified", f"user:{u['id']}")
    return {"ok": True, "email_verified": True}


# ------------------------------------------------------------------ TOTP 2FA / MFA

@router.post("/mfa/setup")
def mfa_setup(ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    secret = generate_totp_secret()
    update("users", ctx, u["id"], {"mfa_pending_secret": encrypt_secret(secret)})
    return {
        "secret": secret,
        "otpauth_uri": totp_provisioning_uri(secret, u["email"]),
        "issuer": "B-X Nexus",
    }


@router.post("/mfa/enable")
def mfa_enable(b: MfaCodeIn, ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    enc = str(u.get("mfa_pending_secret") or "")
    if not enc:
        raise HTTPException(400, "call /auth/mfa/setup first")
    secret = decrypt_secret(enc)
    if not verify_totp(secret, b.code):
        raise HTTPException(400, "invalid 6-digit authenticator code")
    update("users", ctx, u["id"], {"mfa_enabled": True, "mfa_secret": enc, "mfa_pending_secret": "", "mfa_enabled_at": _now_iso()})
    auditlog.record(ctx, "auth.mfa_enabled", f"user:{u['id']}")
    return {"ok": True, "mfa_enabled": True}


@router.post("/mfa/disable")
def mfa_disable(b: MfaCodeIn, ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    if not u.get("mfa_enabled"):
        return {"ok": True, "mfa_enabled": False}
    secret = decrypt_secret(str(u.get("mfa_secret") or ""))
    if not verify_totp(secret, b.code):
        raise HTTPException(400, "invalid 6-digit authenticator code")
    update("users", ctx, u["id"], {"mfa_enabled": False, "mfa_secret": "", "mfa_pending_secret": ""})
    auditlog.record(ctx, "auth.mfa_disabled", f"user:{u['id']}")
    return {"ok": True, "mfa_enabled": False}


# ------------------------------------------------------------------ Scoped API Keys

@router.get("/api-keys")
def list_api_keys(ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    RBAC.require(u, "admin.write")
    rows = list_all("api_keys", ctx)
    rows.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    return [
        {
            "id": k["id"],
            "name": k.get("name"),
            "prefix": k.get("prefix"),
            "role": k.get("role", "Analyst"),
            "revoked": bool(k.get("revoked")),
            "created_by_email": k.get("owner_email"),
            "created_at": k.get("created_at"),
            "last_used_at": k.get("last_used_at"),
            "expires_at": k.get("expires_at"),
        }
        for k in rows
    ]


@router.post("/api-keys")
def create_api_key(b: ApiKeyCreateIn, ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    RBAC.require(u, "admin.write")
    if not b.name.strip():
        raise HTTPException(400, "key name is required")
    if b.role not in RBAC.ROLES:
        raise HTTPException(400, f"role must be one of {RBAC.ROLES}")
    if b.role == "Owner" and RBAC.role_of(u) != "Owner":
        raise HTTPException(403, "only Owner can create an Owner-scoped API key")
    raw_key, key_hash, prefix = generate_api_key("live")
    expires_at = (
        (datetime.now(timezone.utc) + timedelta(days=max(1, min(int(b.expires_days), 365)))).isoformat()
        if b.expires_days
        else None
    )
    rec = insert(
        "api_keys",
        ctx,
        {
            "name": b.name.strip(),
            "prefix": prefix,
            "key_hash": key_hash,
            "role": b.role,
            "revoked": False,
            "created_by": u["id"],
            "owner_email": u["email"],
            "created_at": _now_iso(),
            "last_used_at": None,
            "expires_at": expires_at,
        },
    )
    auditlog.record(ctx, "api_key.create", f"api_key:{rec['id']}", after={"name": rec["name"], "role": b.role})
    return {
        "id": rec["id"],
        "name": rec["name"],
        "prefix": prefix,
        "role": rec["role"],
        "expires_at": expires_at,
        "api_key": raw_key,  # Shown ONCE on creation
    }


@router.delete("/api-keys/{key_id}")
def revoke_api_key(key_id: str, ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    RBAC.require(u, "admin.write")
    rec = sget("api_keys", ctx, key_id)
    if not rec:
        raise HTTPException(404, "API key not found")
    update("api_keys", ctx, key_id, {"revoked": True, "revoked_at": _now_iso()})
    auditlog.record(ctx, "api_key.revoke", f"api_key:{key_id}", before={"name": rec.get("name")})
    return {"ok": True, "id": key_id, "revoked": True}


# ------------------------------------------------------------------ Multi-Org Workspaces

@router.get("/workspaces")
def list_workspaces(ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    accts = [a for a in find_users_by_email(u["email"]) if _can_switch_to(u, a)]
    tenants_by_id = {t["id"]: t.get("name", t["id"][:8]) for t in scan("tenants")}
    out = []
    for a in accts:
        tid = a["tenant_id"]
        out.append({
            "tenant_id": tid,
            "name": tenants_by_id.get(tid, tid[:8]),
            "role": a.get("role", "Viewer"),
            "active": tid == ctx["tenant_id"],
        })
    return out


@router.post("/workspaces")
def create_workspace(b: WorkspaceCreateIn, response: Response, ctx: dict = Depends(get_ctx)):
    if not b.org.strip():
        raise HTTPException(400, "organization name is required")
    u = _current_user(ctx)
    tid = str(uuid.uuid4())
    uid = str(uuid.uuid4())
    insert("tenants", {"tenant_id": tid}, {"id": tid, "name": b.org.strip(), "created_at": _now_iso()})
    new_u = insert(
        "users",
        {"tenant_id": tid},
        {
            "id": uid,
            "email": u["email"],
            "password_hash": u.get("password_hash", ""),
            "role": "Owner",
            "mfa_enabled": bool(u.get("mfa_enabled")),
            "mfa_secret": u.get("mfa_secret", ""),
            "email_verified": bool(u.get("email_verified")),
            "created_at": _now_iso(),
        },
    )
    auditlog.record({"tenant_id": tid, "user_id": uid, "email": u["email"]}, "workspace.create", f"tenant:{tid}", after={"org": b.org.strip()})
    access, refresh, legacy = _tokens_for(new_u)
    _set_auth_cookies(response, access, refresh)
    return {"tenant_id": tid, "name": b.org.strip(), "role": "Owner", "token": legacy, "access_token": access}


@router.post("/switch-org")
def switch_org(b: SwitchOrgIn, response: Response, ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    matches = [a for a in find_users_by_email(u["email"]) if a.get("tenant_id") == b.tenant_id]
    if not matches:
        raise HTTPException(403, "you are not a member of that workspace")
    target = matches[0]
    if not _can_switch_to(u, target):
        raise HTTPException(403, "cross-workspace switch requires verified email and matching credentials")
    access, refresh, legacy = _tokens_for(target)
    _set_auth_cookies(response, access, refresh)
    return {"tenant_id": target["tenant_id"], "role": target.get("role", "Viewer"), "token": legacy, "access_token": access}


@router.delete("/workspace")
def delete_workspace(request: Request, response: Response, ctx: dict = Depends(get_ctx)):
    """Owner-only permanent workspace deletion & session revocation."""
    u = _current_user(ctx)
    RBAC.require(u, "owner.write")
    tid = ctx["tenant_id"]

    # Revoke caller's tokens + invalidate all active sessions for every tenant user
    candidates = []
    auth_hdr = request.headers.get("authorization") or ""
    if auth_hdr.startswith("Bearer "):
        candidates.append(auth_hdr[7:].strip())
    if request.cookies.get("access_token"):
        candidates.append(request.cookies["access_token"])
    if request.cookies.get("refresh_token"):
        candidates.append(request.cookies["refresh_token"])
    for raw in candidates:
        try:
            data = decode_token(raw)
            if data.get("jti"):
                revoke_jti(data["jti"], data.get("exp"), tenant_id="global")
                revoke_jti(data["jti"], data.get("exp"), tenant_id=tid)
        except Exception:
            pass
    if ctx.get("jti"):
        revoke_jti(ctx["jti"], ctx.get("exp"), tenant_id="global")

    cutoff = time.time()
    for member in list_all("users", ctx):
        update("users", ctx, member["id"], {"tokens_valid_after": cutoff})

    collections = (
        "users",
        "nodes",
        "edges",
        "formulas",
        "graph_versions",
        "scenarios",
        "simulation_runs",
        "data_sources",
        "reports",
        "ingest_jobs",
        "audit_log",
        "api_keys",
        "team_invites",
        "password_resets",
        "subscriptions",
        "integrations",
        "integration_runs",
        "conversations",
        "tasks",
        "workflows",
        "metric_observations",
        "tenants",
    )
    for coll in collections:
        for row in list_all(coll, ctx):
            sdelete(coll, ctx, row["id"])
    sdelete("tenants", ctx, tid)

    _clear_auth_cookies(response)
    return {"ok": True, "deleted": True, "tenant_id": tid}


# ------------------------------------------------------------------ Profile, Tenant & Team Members

@router.get("/me")
def me(ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    return {
        "user_id": u["id"],
        "email": u["email"],
        "role": u.get("role", "Viewer"),
        "tenant_id": ctx["tenant_id"],
        "mfa_enabled": bool(u.get("mfa_enabled")),
        "email_verified": bool(u.get("email_verified")),
    }


@router.get("/tenant")
def tenant(ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    t_row = get_by_id_unscoped("tenants", ctx["tenant_id"])
    tname = t_row.get("name", ctx["tenant_id"]) if t_row else ctx["tenant_id"]
    return {
        "tenant_id": ctx["tenant_id"],
        "name": tname,
        "email": u["email"],
        "role": u.get("role", "Viewer"),
        "users": scount("users", ctx),
        "nodes": scount("nodes", ctx),
        "edges": scount("edges", ctx),
        "formulas": scount("formulas", ctx),
        "sources": scount("data_sources", ctx),
    }


@router.get("/users")
def users(ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    RBAC.require(u, "admin.write")
    return [
        {
            "id": x["id"],
            "email": x["email"],
            "role": x.get("role", "Viewer"),
            "mfa_enabled": bool(x.get("mfa_enabled")),
            "email_verified": bool(x.get("email_verified")),
        }
        for x in list_all("users", ctx)
    ]


@router.post("/users")
def invite(b: Invite, ctx: dict = Depends(get_ctx)):
    u = _current_user(ctx)
    RBAC.require(u, "admin.write")
    if b.role not in RBAC.ROLES:
        raise HTTPException(400, f"role must be one of {RBAC.ROLES}")
    if b.role == "Owner" and RBAC.role_of(u) != "Owner":
        raise HTTPException(403, "only Owner can invite another Owner")
    if len(b.password) < 8:
        raise HTTPException(400, "password min 8 chars")
    existing = find_user_by_email(b.email)
    if existing and existing.get("tenant_id") == ctx["tenant_id"]:
        raise HTTPException(409, "email already in tenant")
    if existing:
        raise HTTPException(409, "email already registered")
    from . import billing as _billing
    _billing.check_quota(ctx, "users")
    uid = str(uuid.uuid4())
    saved = insert(
        "users",
        ctx,
        {"id": uid, "email": b.email.strip(), "password_hash": hash_pw(b.password), "role": b.role, "created_at": _now_iso()},
    )
    auditlog.record(ctx, "user.invite", f"user:{uid}", after={"email": b.email.strip(), "role": b.role})
    return {"id": saved["id"], "email": saved["email"], "role": saved["role"]}


@router.post("/invites")
def create_invite_link(b: InviteLinkIn, ctx: dict = Depends(get_ctx)):
    """Create a secure invite token so admins never handle plaintext passwords."""
    u = _current_user(ctx)
    RBAC.require(u, "admin.write")
    if b.role not in RBAC.ROLES:
        raise HTTPException(400, f"role must be one of {RBAC.ROLES}")
    if b.role == "Owner" and RBAC.role_of(u) != "Owner":
        raise HTTPException(403, "only Owner can invite another Owner")
    from . import billing as _billing
    _billing.check_quota(ctx, "users")
    raw = secrets.token_urlsafe(24)
    tok_id = _hash_token(raw)
    expires_at = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    invite_url = f"{settings.APP_URL}/signup?invite={raw}"
    t_row = get_by_id_unscoped("tenants", ctx["tenant_id"])
    from ..services import mailer
    mail_res = mailer.send_invite_email(b.email.strip(), invite_url, (t_row or {}).get("name") or "B-X Nexus", b.role)
    email_sent = bool(mail_res.get("sent"))
    insert(
        "team_invites",
        ctx,
        {
            "id": tok_id,
            "email": b.email.strip(),
            "role": b.role,
            "invited_by": u["email"],
            "expires_at": expires_at,
            "accepted": False,
            "email_sent": email_sent,
            "created_at": _now_iso(),
        },
    )
    auditlog.record(ctx, "user.invite_link", f"invite:{tok_id[:8]}", after={"email": b.email.strip(), "role": b.role})
    out = {
        "ok": True,
        "email": b.email.strip(),
        "role": b.role,
        "expires_at": expires_at,
        "email_sent": email_sent,
    }
    if _is_dev() or not mailer.is_configured():
        out["invite_token"] = raw
        out["invite_url"] = invite_url
    return out


@router.post("/invites/accept")
def accept_invite(b: InviteAcceptIn, response: Response):
    if len(b.password or "") < 8:
        raise HTTPException(400, "password min 8 chars")
    tok_id = _hash_token((b.token or "").strip())
    inv = get_by_id_unscoped("team_invites", tok_id)
    if not inv or inv.get("accepted"):
        raise HTTPException(400, "invalid or already used invite token")
    if datetime.fromisoformat(str(inv["expires_at"]).replace("Z", "+00:00")) < datetime.now(timezone.utc):
        raise HTTPException(400, "invite link expired")
    tid = inv["tenant_id"]
    from . import billing as _billing
    _billing.check_quota({"tenant_id": tid}, "users")
    uid = str(uuid.uuid4())
    user = insert(
        "users",
        {"tenant_id": tid},
        {
            "id": uid,
            "email": inv["email"],
            "password_hash": hash_pw(b.password),
            "role": inv.get("role", "Viewer"),
            "email_verified": bool(inv.get("email_sent") or inv.get("email_verified")),
            "created_at": _now_iso(),
        },
    )
    update("team_invites", {"tenant_id": tid}, tok_id, {"accepted": True, "accepted_at": _now_iso()})
    auditlog.record({"tenant_id": tid, "user_id": uid, "email": inv["email"]}, "user.invite_accept", f"user:{uid}")
    access, refresh, legacy = _tokens_for(user)
    _set_auth_cookies(response, access, refresh)
    return {"tenant_id": tid, "role": user["role"], "token": legacy, "access_token": access, "refresh_token": refresh}


@router.patch("/users/{uid}")
def set_role(uid: str, b: RolePatch, ctx: dict = Depends(get_ctx)):
    me = _current_user(ctx)
    RBAC.require(me, "admin.write")
    if b.role not in RBAC.ROLES:
        raise HTTPException(400, f"role must be one of {RBAC.ROLES}")
    target = get_user(ctx.get("tenant_id", ""), uid)
    if not target:
        raise HTTPException(404, "user not found")
    if b.role == "Owner" and RBAC.role_of(me) != "Owner":
        raise HTTPException(403, "only Owner can grant Owner")
    if RBAC.role_of(target) == "Owner" and RBAC.role_of(me) != "Owner":
        raise HTTPException(403, "only Owner can change another Owner")
    if target["id"] == me["id"] and b.role != RBAC.role_of(me):
        others = [x for x in list_all("users", ctx) if x["id"] != me["id"] and x.get("role") == "Owner"]
        if RBAC.role_of(me) == "Owner" and not others:
            raise HTTPException(400, "cannot demote the last Owner — promote someone else first")
    update("users", {"tenant_id": target["tenant_id"]}, uid, {"role": b.role})
    auditlog.record(ctx, "user.role_change", f"user:{uid}", before={"role": target.get("role")}, after={"role": b.role})
    return {"id": uid, "email": target.get("email"), "role": b.role}


@router.delete("/users/{uid}")
def remove_user(uid: str, ctx: dict = Depends(get_ctx)):
    me = _current_user(ctx)
    RBAC.require(me, "admin.write")
    target = get_user(ctx.get("tenant_id", ""), uid)
    if not target:
        raise HTTPException(404, "user not found")
    if target["id"] == me["id"]:
        raise HTTPException(400, "cannot remove yourself")
    if target.get("role") == "Owner":
        owners = [x for x in list_all("users", ctx) if x.get("role") == "Owner" and x["id"] != uid]
        if not owners:
            raise HTTPException(400, "cannot remove the last Owner")
        if RBAC.role_of(me) != "Owner":
            raise HTTPException(403, "only Owner can remove another Owner")
    sdelete("users", {"tenant_id": target["tenant_id"]}, uid)
    auditlog.record(ctx, "user.remove", f"user:{uid}", before={"email": target.get("email"), "role": target.get("role")})
    return {"ok": True}


@router.get("/roles")
def role_matrix(ctx: dict = Depends(get_ctx)):
    me = _current_user(ctx)
    role = RBAC.role_of(me)
    actions = sorted(RBAC.POLICY.keys())
    return {
        "role": role,
        "roles": list(RBAC.ROLES),
        "policy": dict(RBAC.POLICY),
        "capabilities": {a: RBAC.can(role, a) for a in actions},
    }
