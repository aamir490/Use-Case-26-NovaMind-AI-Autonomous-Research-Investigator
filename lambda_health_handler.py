"""Minimal dependency-free API Gateway HTTP API health handler for Phase D1."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

_BASE_HEADERS = {
    "Cache-Control": "no-store, no-cache, max-age=0, must-revalidate",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Content-Type": "application/json; charset=utf-8",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


def handler(event: Mapping[str, Any], _context: object) -> dict[str, object]:
    """Handle only API Gateway HTTP API payload v2 ``GET /health``."""

    if not isinstance(event, Mapping):
        return _response(400, {"error": {"code": "invalid_request", "message": "Invalid request."}})

    method, path = _request_target(event)
    if method is None or path is None:
        return _response(400, {"error": {"code": "invalid_request", "message": "Invalid request."}})
    if path != "/health":
        return _response(404, {"error": {"code": "not_found", "message": "Not found."}})
    if method != "GET":
        response = _response(
            405,
            {"error": {"code": "method_not_allowed", "message": "Method not allowed."}},
        )
        response["headers"] = {**response["headers"], "Allow": "GET"}
        return response
    return _response(200, {"status": "ok"})


def _request_target(event: Mapping[str, Any]) -> tuple[str | None, str | None]:
    request_context = event.get("requestContext")
    http_context = request_context.get("http") if isinstance(request_context, Mapping) else None
    method = http_context.get("method") if isinstance(http_context, Mapping) else None
    path = event.get("rawPath")
    if not isinstance(method, str) or not isinstance(path, str):
        return None, None
    normalized_method = method.upper()
    if not normalized_method or len(normalized_method) > 16 or not path.startswith("/"):
        return None, None
    return normalized_method, path


def _response(status_code: int, body: Mapping[str, object]) -> dict[str, object]:
    return {
        "statusCode": status_code,
        "headers": dict(_BASE_HEADERS),
        "isBase64Encoded": False,
        "body": json.dumps(body, separators=(",", ":")),
    }
