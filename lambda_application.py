"""AWS Lambda entry point for the authenticated NovaMind API."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from lambda_adapter import ApiGatewayV2Adapter
from logging_config import logger
from runtime_app import create_runtime_app

_adapter: ApiGatewayV2Adapter | None = None


def handler(event: Mapping[str, Any], context: object) -> dict[str, Any]:
    """Lazily compose the application and process one HTTP API payload-v2 event."""

    global _adapter
    try:
        if _adapter is None:
            _adapter = ApiGatewayV2Adapter(create_runtime_app())
        return _adapter(event, context)
    except Exception as exc:
        logger.error(
            "lambda_application_unavailable",
            extra={"event": "lambda_application_unavailable", "code": type(exc).__name__},
        )
        return {
            "statusCode": 503,
            "headers": {
                "cache-control": "no-store",
                "content-type": "application/json; charset=utf-8",
                "x-content-type-options": "nosniff",
            },
            "body": '{"error":{"code":"service_unavailable","message":"Service unavailable."}}',
            "isBase64Encoded": False,
        }
