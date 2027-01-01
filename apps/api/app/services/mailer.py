"""Transactional Email Service for B-X Nexus (Resend API or SMTP/STARTTLS).

Sends branded emails for email verification, password resets, and workspace
team invitations. Safely no-ops in local dev/pytest when neither RESEND_API_KEY
nor SMTP_HOST is configured.
"""
from __future__ import annotations

import os
import re
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape as _html_escape
from typing import Any

import httpx

from ..core.config import settings


def is_configured() -> bool:
    return bool(
        (settings.RESEND_API_KEY or os.environ.get("RESEND_API_KEY", "")).strip()
        or (settings.SMTP_HOST or os.environ.get("SMTP_HOST", "")).strip()
    )


def send_email(to_email: str, subject: str, html_body: str, text_body: str = "") -> dict[str, Any]:
    """Send a transactional email via Resend or SMTP. Never raises into auth flows."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return {"sent": False, "provider": "test_noop", "to": to_email}

    resend_key = (settings.RESEND_API_KEY or os.environ.get("RESEND_API_KEY", "")).strip()
    from_addr = (settings.EMAIL_FROM or "B-X Nexus <no-reply@bxnexus.com>").strip()

    if resend_key:
        try:
            with httpx.Client(timeout=10.0) as client:
                r = client.post(
                    "https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {resend_key}", "Content-Type": "application/json"},
                    json={
                        "from": from_addr,
                        "to": [to_email],
                        "subject": subject,
                        "html": html_body,
                        "text": text_body or subject,
                    },
                )
            return {"sent": 200 <= r.status_code < 300, "provider": "resend", "status_code": r.status_code}
        except Exception as e:
            return {"sent": False, "provider": "resend", "error": str(e)[:160]}

    smtp_host = (settings.SMTP_HOST or os.environ.get("SMTP_HOST", "")).strip()
    if smtp_host:
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = from_addr
            msg["To"] = to_email
            if text_body:
                msg.attach(MIMEText(text_body, "plain"))
            msg.attach(MIMEText(html_body, "html"))
            port = int(settings.SMTP_PORT or 587)
            with smtplib.SMTP(smtp_host, port, timeout=10) as server:
                server.starttls()
                if settings.SMTP_USER and settings.SMTP_PASSWORD:
                    server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                server.sendmail(from_addr, [to_email], msg.as_string())
            return {"sent": True, "provider": "smtp"}
        except Exception as e:
            return {"sent": False, "provider": "smtp", "error": str(e)[:160]}

    return {"sent": False, "provider": "unconfigured", "to": to_email}


def _wrap(title: str, body_html: str) -> str:
    return (
        "<div style='font-family:Inter,system-ui,sans-serif;max-width:520px;margin:0 auto;padding:24px;"
        "background:#F8F7F4;color:#1E293B;border-radius:10px;border:1px solid #E2E8F0'>"
        "<p style='font-size:12px;font-weight:700;letter-spacing:0.1em;text-transform:uppercase;color:#0F766E;margin:0'>B-X NEXUS</p>"
        f"<h2 style='font-size:18px;margin:8px 0 12px;color:#1E293B'>{title}</h2>"
        f"{body_html}"
        "<p style='margin-top:20px;font-size:11px;color:#64748B'>B-X Nexus · Insight, connected.</p>"
        "</div>"
    )


def send_verification_email(to_email: str, token: str, org_name: str = "") -> dict[str, Any]:
    url = f"{settings.APP_URL.rstrip('/')}/settings?verify_token={token}"
    safe_org = _html_escape(org_name or "B-X Nexus", quote=True)
    safe_tok = _html_escape(token, quote=True)
    safe_url = _html_escape(url, quote=True)
    html_body = _wrap(
        "Verify your email address",
        f"<p style='font-size:13.5px;color:#475569'>Confirm your email for <b>{safe_org}</b> using the token below or link:</p>"
        f"<p style='font-family:monospace;background:#fff;padding:10px;border:1px solid #CBD5E1;border-radius:6px;font-size:13px'>{safe_tok}</p>"
        f"<p><a href='{safe_url}' style='display:inline-block;background:#0F766E;color:#fff;padding:9px 16px;border-radius:6px;text-decoration:none;font-weight:600;font-size:13px'>Verify Email</a></p>",
    )
    return send_email(to_email, "Verify your B-X Nexus email", html_body, f"Verify your B-X Nexus email: {url} (token: {token})")


def send_password_reset_email(to_email: str, reset_url: str, token: str) -> dict[str, Any]:
    safe_url = _html_escape(reset_url, quote=True)
    safe_tok = _html_escape(token, quote=True)
    html_body = _wrap(
        "Reset your B-X Nexus password",
        f"<p style='font-size:13.5px;color:#475569'>A password reset was requested for your account. This link expires in 30 minutes.</p>"
        f"<p><a href='{safe_url}' style='display:inline-block;background:#0F766E;color:#fff;padding:9px 16px;border-radius:6px;text-decoration:none;font-weight:600;font-size:13px'>Reset Password</a></p>"
        f"<p style='font-size:11.5px;color:#64748B'>Token: <code>{safe_tok}</code></p>",
    )
    return send_email(to_email, "Reset your B-X Nexus password", html_body, f"Reset your password: {reset_url}")


def send_invite_email(to_email: str, invite_url: str, org_name: str, role: str) -> dict[str, Any]:
    clean_org = re.sub(r"[\r\n]+", " ", org_name or "B-X Nexus")
    safe_org = _html_escape(clean_org, quote=True)
    safe_role = _html_escape(role, quote=True)
    safe_url = _html_escape(invite_url, quote=True)
    html_body = _wrap(
        f"You're invited to {safe_org} on B-X Nexus",
        f"<p style='font-size:13.5px;color:#475569'>You have been invited as <b>{safe_role}</b> to join <b>{safe_org}</b>.</p>"
        f"<p><a href='{safe_url}' style='display:inline-block;background:#0F766E;color:#fff;padding:9px 16px;border-radius:6px;text-decoration:none;font-weight:600;font-size:13px'>Accept Invitation</a></p>",
    )
    return send_email(to_email, f"Invitation to join {clean_org} on B-X Nexus", html_body, f"Accept your invite: {invite_url}")
