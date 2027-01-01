"""Authenticated AES-256-GCM encryption-at-rest for connector credentials & secrets.

Uses `cryptography.hazmat.primitives.ciphers.aead.AESGCM` with versioned envelopes:
  enc:v2:<key_id>:<base64(nonce_12B + ciphertext_with_tag)>

Key isolation: derives DEK strictly from `SECRET_ENCRYPTION_KEY` (never coupled
to `JWT_SECRET`, so JWT rotation never invalidates stored customer secrets).
Backwards-compatible decryption supports legacy `enc:v1:` and plaintext rows.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import settings

PREFIX_V2 = "enc:v2:"
PREFIX_V1 = "enc:v1:"
KEY_ID = "k1"


def _v2_key() -> bytes:
    raw = (os.environ.get("SECRET_ENCRYPTION_KEY") or settings.SECRET_ENCRYPTION_KEY or "").strip()
    if not raw:
        if (settings.ENV or "").strip().lower() in ("production", "prod"):
            raise RuntimeError("SECRET_ENCRYPTION_KEY is required in production")
        raw = "bx-nexus-local-dev-secret-encryption-key-v2-32bytes"
    return hashlib.sha256(b"bx-aes256gcm-v2:" + raw.encode("utf-8")).digest()


def _v1_legacy_keys() -> tuple[bytes, bytes]:
    master = (os.environ.get("SECRET_ENCRYPTION_KEY") or settings.JWT_SECRET or "bx-nexus-dev-key").encode("utf-8")
    return (
        hashlib.sha256(b"bx-enc:" + master).digest(),
        hashlib.sha256(b"bx-mac:" + master).digest(),
    )


def _v1_keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest())
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext: str) -> str:
    if not plaintext or not isinstance(plaintext, str):
        return plaintext
    if plaintext.startswith(PREFIX_V2):
        return plaintext
    # Re-encrypt legacy enc:v1: into AES-256-GCM enc:v2: on write
    if plaintext.startswith(PREFIX_V1):
        plaintext = decrypt_secret(plaintext)
        if not plaintext:
            return ""
    aes = AESGCM(_v2_key())
    nonce = secrets.token_bytes(12)
    ct = aes.encrypt(nonce, plaintext.encode("utf-8"), associated_data=KEY_ID.encode("ascii"))
    blob = base64.urlsafe_b64encode(nonce + ct).decode("ascii")
    return f"{PREFIX_V2}{KEY_ID}:{blob}"


def decrypt_secret(value: str) -> str:
    if not value or not isinstance(value, str):
        return value
    if value.startswith(PREFIX_V2):
        try:
            rest = value[len(PREFIX_V2):]
            kid, blob = rest.split(":", 1)
            raw = base64.urlsafe_b64decode(blob.encode("ascii"))
            nonce, ct = raw[:12], raw[12:]
            aes = AESGCM(_v2_key())
            return aes.decrypt(nonce, ct, associated_data=kid.encode("ascii")).decode("utf-8")
        except Exception as e:
            raise ValueError(f"Secret decryption failed (key mismatch or tampered ciphertext): {type(e).__name__}")
    if value.startswith(PREFIX_V1):
        try:
            raw = base64.urlsafe_b64decode(value[len(PREFIX_V1):].encode("ascii"))
            nonce, tag, ct = raw[:16], raw[16:48], raw[48:]
            enc_key, mac_key = _v1_legacy_keys()
            expected = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
            if not hmac.compare_digest(tag, expected):
                return ""
            ks = _v1_keystream(enc_key, nonce, len(ct))
            return bytes(a ^ b for a, b in zip(ct, ks)).decode("utf-8")
        except Exception:
            return ""
    return value
