"""Small API Gateway HTTP API payload-v2 adapter for the NovaMind ASGI app."""

from __future__ import annotations

import asyncio
import base64
import binascii
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

AsgiApplication = Callable[
    [dict[str, Any], Callable[[], Awaitable[dict[str, Any]]], Callable[[dict[str, Any]], Awaitable[None]]],
    Awaitable[None],
]

_MAX_REQUEST_BYTES = 10_000_000
_MAX_RESPONSE_BYTES = 6_000_000
_HOP_BY_HOP_HEADERS = frozenset(
    {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "upgrade"}
)


class ApiGatewayV2Adapter:
    """Translate one buffered API Gateway v2 request into one ASGI HTTP call."""

    def __init__(self, app: AsgiApplication) -> None:
        if not callable(app):
            raise TypeError("ASGI application is required.")
        self._app = app

    def __call__(self, event: Mapping[str, Any], context: object) -> dict[str, Any]:
        try:
            scope, body = _request(event, context)
            return asyncio.run(self._invoke(scope, body))
        except ValueError:
            return _error_response(400, "invalid_request")
        except Exception:
            return _error_response(500, "internal_error")

    async def _invoke(self, scope: dict[str, Any], body: bytes) -> dict[str, Any]:
        request_sent = False
        response_started = False
        status_code = 500
        response_headers: list[tuple[bytes, bytes]] = []
        response_body = bytearray()

        async def receive() -> dict[str, Any]:
            nonlocal request_sent
            if request_sent:
                return {"type": "http.disconnect"}
            request_sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message: dict[str, Any]) -> None:
            nonlocal response_started, status_code, response_headers
            message_type = message.get("type")
            if message_type == "http.response.start":
                if response_started:
                    raise RuntimeError("ASGI response started twice.")
                status = message.get("status")
                headers = message.get("headers", [])
                if type(status) is not int or not 100 <= status <= 599 or not isinstance(headers, list):
                    raise RuntimeError("Invalid ASGI response start.")
                response_started = True
                status_code = status
                response_headers = headers
                return
            if message_type != "http.response.body" or not response_started:
                raise RuntimeError("Invalid ASGI response sequence.")
            chunk = message.get("body", b"")
            if not isinstance(chunk, bytes):
                raise RuntimeError("Invalid ASGI response body.")
            response_body.extend(chunk)
            if len(response_body) > _MAX_RESPONSE_BYTES:
                raise RuntimeError("ASGI response exceeds the Lambda proxy limit.")
            # API Gateway receives the complete buffered result after the ASGI app
            # finishes. The bounded accumulator handles ordinary multi-chunk bodies.

        await self._app(scope, receive, send)
        if not response_started:
            raise RuntimeError("ASGI application did not start a response.")
        return _response(status_code, response_headers, bytes(response_body))


def _request(event: Mapping[str, Any], context: object) -> tuple[dict[str, Any], bytes]:
    if not isinstance(event, Mapping) or event.get("version") != "2.0":
        raise ValueError("Unsupported API Gateway event.")
    request_context = event.get("requestContext")
    http = request_context.get("http") if isinstance(request_context, Mapping) else None
    headers = event.get("headers")
    method = http.get("method") if isinstance(http, Mapping) else None
    path = event.get("rawPath")
    query = event.get("rawQueryString", "")
    if (
        not isinstance(headers, Mapping)
        or not isinstance(method, str)
        or not method
        or not isinstance(path, str)
        or not path.startswith("/")
        or not isinstance(query, str)
    ):
        raise ValueError("Malformed API Gateway event.")

    body_value = event.get("body", "")
    if body_value is None:
        body = b""
    elif not isinstance(body_value, str):
        raise ValueError("Malformed API Gateway request body.")
    elif event.get("isBase64Encoded") is True:
        try:
            body = base64.b64decode(body_value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Malformed API Gateway request body.") from exc
    else:
        body = body_value.encode("utf-8")
    if len(body) > _MAX_REQUEST_BYTES:
        raise ValueError("API Gateway request body is too large.")

    normalized_headers: list[tuple[bytes, bytes]] = []
    for name, value in headers.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise ValueError("Malformed API Gateway headers.")
        normalized_headers.append((name.lower().encode("latin-1"), value.encode("latin-1")))
    cookies = event.get("cookies", [])
    if cookies:
        if not isinstance(cookies, list) or not all(isinstance(cookie, str) for cookie in cookies):
            raise ValueError("Malformed API Gateway cookies.")
        normalized_headers.append((b"cookie", "; ".join(cookies).encode("latin-1")))

    source_ip = http.get("sourceIp", "") if isinstance(http, Mapping) else ""
    host = str(headers.get("host", "lambda"))
    scheme = str(headers.get("x-forwarded-proto", "https"))
    return (
        {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": str(http.get("protocol", "HTTP/1.1")).removeprefix("HTTP/"),
            "method": method.upper(),
            "scheme": scheme,
            "path": path,
            "raw_path": path.encode("utf-8"),
            "query_string": query.encode("latin-1"),
            "root_path": "",
            "headers": normalized_headers,
            "client": (str(source_ip), 0),
            "server": (host, 443 if scheme == "https" else 80),
            "state": {},
            "aws.event": event,
            "aws.context": context,
        },
        body,
    )


def _response(status_code: int, headers: list[tuple[bytes, bytes]], body: bytes) -> dict[str, Any]:
    response_headers: dict[str, str] = {}
    cookies: list[str] = []
    content_type = ""
    for raw_name, raw_value in headers:
        name = raw_name.decode("latin-1").lower()
        value = raw_value.decode("latin-1")
        if name == "set-cookie":
            cookies.append(value)
        elif name not in _HOP_BY_HOP_HEADERS:
            response_headers[name] = value
        if name == "content-type":
            content_type = value.lower()
    text_response = content_type.startswith("text/") or any(
        marker in content_type for marker in ("application/json", "+json", "application/xml", "+xml")
    )
    if text_response:
        try:
            response_body = body.decode("utf-8")
            encoded = False
        except UnicodeDecodeError:
            response_body = base64.b64encode(body).decode("ascii")
            encoded = True
    else:
        response_body = base64.b64encode(body).decode("ascii") if body else ""
        encoded = bool(body)
    response: dict[str, Any] = {
        "statusCode": status_code,
        "headers": response_headers,
        "body": response_body,
        "isBase64Encoded": encoded,
    }
    if cookies:
        response["cookies"] = cookies
    return response


def _error_response(status_code: int, code: str) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "cache-control": "no-store",
            "content-type": "application/json; charset=utf-8",
            "x-content-type-options": "nosniff",
        },
        "body": f'{{"error":{{"code":"{code}","message":"Request failed."}}}}',
        "isBase64Encoded": False,
    }
