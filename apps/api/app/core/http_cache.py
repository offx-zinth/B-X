"""Tiny HTTP caching helpers: strong ETags + conditional GET (304).

ETags are SHA-256 over canonical (sorted-key) JSON of
``{tenant_id, graph_version, payload}`` so a validator never collides
across tenants or graph versions, and identical payloads always produce
identical validators (deterministic export / desktop-cache friendly).
"""
from __future__ import annotations

import hashlib
import json

from fastapi import Request
from fastapi.responses import JSONResponse, Response

CACHE_CONTROL = "private, no-cache"


def canonical_dumps(obj) -> bytes:
    """Canonical JSON bytes: sorted keys, tight separators, str() fallback."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode("utf-8")


def content_hash(obj) -> str:
    """Hex SHA-256 of the canonical JSON encoding of ``obj``."""
    return hashlib.sha256(canonical_dumps(obj)).hexdigest()


def compute_etag(tenant_id, graph_version, payload_obj) -> str:
    """Strong quoted ETag binding tenant + graph version + payload."""
    material = {
        "tenant_id": str(tenant_id or ""),
        "graph_version": int(graph_version or 0),
        "payload": payload_obj,
    }
    return '"' + content_hash(material) + '"'


def _normalize_tag(token: str) -> str:
    t = token.strip()
    if t[:2].lower() == "w/":
        t = t[2:].strip()
    return t.strip().strip('"')


def if_none_match_matches(header_value: str | None, etag: str) -> bool:
    """True if an If-None-Match header matches ``etag`` (handles lists, W/, *)."""
    if not header_value:
        return False
    want = _normalize_tag(etag)
    for token in header_value.split(","):
        token = token.strip()
        if token == "*":
            return True
        if _normalize_tag(token) == want:
            return True
    return False


def maybe_not_modified(request: Request | None, etag: str) -> Response | None:
    """Return a 304 response when the client already holds this ETag, else None."""
    header = request.headers.get("if-none-match") if request is not None else None
    if if_none_match_matches(header, etag):
        return Response(
            status_code=304,
            headers={"ETag": etag, "Cache-Control": CACHE_CONTROL},
        )
    return None


def etag_headers(etag: str) -> dict:
    return {"ETag": etag, "Cache-Control": CACHE_CONTROL}


def json_response(request, tenant_id, graph_version, payload, etag_payload=None) -> Response:
    """JSON response with ETag/Cache-Control, or 304 if the client is current.

    ``etag_payload`` defaults to ``payload``; pass a stable projection when
    the wire payload carries volatile fields (e.g. report ``generated_at``).
    The 200 body is exactly ``payload`` — unchanged shape.
    """
    etag = compute_etag(
        tenant_id, graph_version, payload if etag_payload is None else etag_payload
    )
    not_modified = maybe_not_modified(request, etag)
    if not_modified is not None:
        return not_modified
    return JSONResponse(content=payload, headers=etag_headers(etag))
