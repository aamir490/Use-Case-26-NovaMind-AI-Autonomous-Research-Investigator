"""Lazy Boto3 clients for explicit Phase 2B storage and job operations."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from config import Settings
from errors import ProviderUnavailable


def _session(settings: Settings, session_factory: Callable[..., Any] | None = None) -> Any:
    if session_factory is None:
        try:
            import boto3
        except ImportError as exc:
            raise ProviderUnavailable() from exc
        session_factory = boto3.Session
    try:
        return session_factory(region_name=settings.aws_region)
    except Exception as exc:
        raise ProviderUnavailable() from exc


def create_s3_client(
    settings: Settings,
    *,
    session_factory: Callable[..., Any] | None = None,
) -> Any:
    return _session(settings, session_factory).client("s3", region_name=settings.aws_region)


def create_bedrock_agent_client(
    settings: Settings,
    *,
    session_factory: Callable[..., Any] | None = None,
) -> Any:
    return _session(settings, session_factory).client(
        "bedrock-agent",
        region_name=settings.aws_region,
    )


def create_direct_bedrock_agent_client(
    settings: Settings,
    *,
    session_factory: Callable[..., Any] | None = None,
) -> Any:
    """Create a no-retry client for durable, worker-controlled document operations."""

    try:
        from botocore.config import Config
    except ImportError as exc:
        raise ProviderUnavailable() from exc
    return _session(settings, session_factory).client(
        "bedrock-agent",
        region_name=settings.aws_region,
        config=Config(
            connect_timeout=settings.bedrock_connect_timeout_seconds,
            read_timeout=settings.bedrock_read_timeout_seconds,
            retries={"mode": "standard", "total_max_attempts": 1},
        ),
    )
