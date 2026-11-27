"""Lazy Bedrock Agent Runtime client factory for explicit retrieval operations."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from botocore.config import Config as BotocoreConfig

from config import Settings
from errors import ProviderUnavailable


class BedrockRetrieveClient(Protocol):
    """Minimal injected boundary for the Bedrock Knowledge Bases Retrieve API."""

    def retrieve(self, **payload: Any) -> dict[str, Any]: ...


def create_bedrock_agent_runtime_client(
    settings: Settings,
    *,
    session_factory: Callable[..., Any] | None = None,
) -> BedrockRetrieveClient:
    """Create a client only when a retrieval operation explicitly needs one.

    Boto3 resolves credentials through the standard provider chain, including an
    attached Lambda execution role. No profile or credential is selected here.
    """
    if session_factory is None:
        try:
            import boto3
        except ImportError as exc:
            raise ProviderUnavailable() from exc
        session_factory = boto3.Session

    try:
        session = session_factory(region_name=settings.aws_region)
        return session.client(
            "bedrock-agent-runtime",
            region_name=settings.aws_region,
            config=BotocoreConfig(
                connect_timeout=settings.bedrock_connect_timeout_seconds,
                read_timeout=settings.bedrock_read_timeout_seconds,
                retries={"total_max_attempts": settings.bedrock_max_attempts, "mode": "standard"},
            ),
        )
    except Exception as exc:
        raise ProviderUnavailable() from exc
