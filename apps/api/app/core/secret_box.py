"""Lightweight authenticated encryption-at-rest for connector secrets.

Uses stdlib HMAC-SHA256 + SHA-256 keystream (CTR mode) keyed from
SECRET_ENCRYPTION_KEY (or derived from JWT_SECRET), prefixed with `enc:v1:`.
Transparently decrypts legacy plaintext values so existing rows never break.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

from .config import settings

PREFIX = "enc:v1:"


def _keys() -> tuple[bytes, bytes]:
    master = (os.environ.get("SECRET_ENCRYPTION_KEY") or settings.JWT_SECRET or "bx-nexus-dev-key").encode("utf-8")
    enc_key = hashlib.sha256(b"bx-enc:" + master).digest()
    mac_key = hashlib.sha256(b"bx-mac:" + master).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext: str) -> str:
    if not plaintext or plaintext.startswith(PREFIX):
        return plaintext
    enc_key, mac_key = _keys()
    nonce = secrets.token_bytes(16)
    pt = plaintext.encode("utf-8")
    ks = _keystream(enc_key, nonce, len(pt))
    ct = bytes(a ^ b for a, b in zip(pt, ks))
    tag = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
    token = base64.urlsafe_b64encode(nonce + tag + ct).decode("ascii")
    return PREFIX + token


def decrypt_secret(value: str) -> str:
    if not value or not isinstance(value, str) or not value.startswith(PREFIX):
        return value
    try:
        raw = base64.urlsafe_b64decode(value[len(PREFIX):].encode("ascii"))
        nonce, tag, ct = raw[:16], raw[16:48], raw[48:]
        enc_key, mac_key = _keys()
        expected = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            return ""
        ks = _keystream(enc_key, nonce, len(ct))
        return bytes(a ^ b for a, b in zip(ct, ks)).decode("utf-8")
    except Exception:
        return ""
