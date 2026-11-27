"""Fail-closed Lambda bridge for the optional Amazon Bedrock AgentCore runtime."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol
from uuid import UUID, uuid4

from botocore.config import Config as BotocoreConfig

from agentcore_contract import AgentCoreInvocation, AgentCoreResult
from auth.models import AuthenticatedUser, MembershipStatus, Permission
from config import SETTINGS, Settings
from logging_config import logger
from rag.agentic import AgenticRagResult, AgenticRagStatus


class AgentCoreRuntimeClient(Protocol):
    def invoke_agent_runtime(self, **kwargs: Any) -> Mapping[str, Any]: ...


class AgentCoreResearchService:
    """Invoke a single exact runtime without retries or a direct-RAG fallback."""

    def __init__(
        self,
        *,
        settings: Settings = SETTINGS,
        client: AgentCoreRuntimeClient,
        correlation_factory: Callable[[], UUID] = uuid4,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not settings.agentcore_enabled or not settings.agentcore_runtime_arn:
            raise ValueError("AgentCore runtime routing is not configured.")
        self._settings = settings
        self._client = client
        self._correlation_factory = correlation_factory
        self._monotonic = monotonic

    def research(
        self,
        question: str,
        user: AuthenticatedUser | None,
        **_: Any,
    ) -> AgenticRagResult:
        if not _authorized(user) or not isinstance(user, AuthenticatedUser):
            return _result(AgenticRagStatus.AUTHORIZATION_ERROR, question, "trusted_context_required")

        correlation_id = self._correlation_factory()
        try:
            payload = AgentCoreInvocation(
                issuer=user.identity.issuer,
                subject=user.identity.subject,
                question=question,
                correlation_id=correlation_id,
            )
        except ValueError:
            return _result(AgenticRagStatus.AUTHORIZATION_ERROR, question, "invalid_runtime_context")

        started = self._monotonic()
        logger.info(
            "agentcore_invocation_started",
            extra={
                "event": "agentcore_invocation_started",
                "component": "lambda_bridge",
                "correlation_id": str(correlation_id),
            },
        )
        try:
            response = self._client.invoke_agent_runtime(
                agentRuntimeArn=self._settings.agentcore_runtime_arn,
                runtimeSessionId=str(correlation_id),
                contentType="application/json",
                accept="application/json",
                payload=payload.model_dump_json().encode("utf-8"),
            )
            result = _parse_response(response, self._settings.agentcore_max_response_bytes)
        except Exception:
            result = _result(AgenticRagStatus.AGENT_ERROR, question, "agentcore_runtime_unavailable")

        logger.info(
            "agentcore_invocation_completed",
            extra={
                "event": "agentcore_invocation_completed",
                "component": "lambda_bridge",
                "correlation_id": str(correlation_id),
                "agent_status": result.status.value,
                "latency_ms": round((self._monotonic() - started) * 1_000),
            },
        )
        return result


def create_agentcore_runtime_client(
    settings: Settings = SETTINGS,
    *,
    session_factory: Callable[..., Any] | None = None,
) -> AgentCoreRuntimeClient:
    """Create an execution-role client with explicit no-retry and deadline controls."""

    if session_factory is None:
        import boto3

        session_factory = boto3.Session
    session = session_factory(region_name=settings.aws_region)
    return session.client(
        "bedrock-agentcore",
        region_name=settings.aws_region,
        config=BotocoreConfig(
            connect_timeout=2,
            read_timeout=settings.agentcore_invocation_timeout_seconds,
            retries={"total_max_attempts": 1, "mode": "standard"},
        ),
    )


def _authorized(user: AuthenticatedUser | None) -> bool:
    return (
        isinstance(user, AuthenticatedUser)
        and user.principal.authenticated
        and user.membership.status is MembershipStatus.ACTIVE
        and user.permits(Permission.PRIVATE_RAG)
        and bool(user.identity.issuer)
        and bool(user.identity.subject)
    )


def _parse_response(response: Mapping[str, Any], maximum_bytes: int) -> AgenticRagResult:
    content_type = response.get("contentType")
    body = response.get("response")
    if not isinstance(content_type, str) or not content_type.lower().startswith("application/json"):
        raise ValueError("AgentCore runtime did not return JSON.")
    if not hasattr(body, "read"):
        raise ValueError("AgentCore runtime response is missing.")
    raw = body.read(maximum_bytes + 1)
    if not isinstance(raw, bytes) or len(raw) > maximum_bytes:
        raise ValueError("AgentCore runtime response is invalid.")
    return AgentCoreResult.model_validate_json(raw).to_result()


def _result(status: AgenticRagStatus, question: str, code: str) -> AgenticRagResult:
    return AgenticRagResult(status=status, question=question, error_code=code)
