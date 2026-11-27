"""HTTP entrypoint for a private, Lambda-invoked Amazon Bedrock AgentCore runtime."""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import Event
from typing import Any, Protocol

from botocore.config import Config as BotocoreConfig
from fastapi import FastAPI

from agentcore_contract import AgentCoreInvocation, AgentCoreResult
from auth.dynamodb_membership import DynamoDbMembershipRepository, DynamoMembershipRecord
from auth.runtime_identity import authenticated_user_from_membership_record
from config import SETTINGS, Settings
from ingestion.dynamodb_lifecycle import DynamoDbLifecycleRepository
from ingestion.document_repository import DocumentRepository
from logging_config import logger
from rag.agentic import AgenticRagResearchService, AgenticRagStatus
from rag.service import CloudWatchRagTelemetry, KnowledgeBaseRetriever


class MembershipResolver(Protocol):
    def resolve(self, subject: str, issuer: str) -> DynamoMembershipRecord | None: ...


class RuntimeResearchService(Protocol):
    def research(self, question: str, user: Any, **kwargs: Any) -> Any: ...


def create_agentcore_runtime_app(
    settings: Settings = SETTINGS,
    *,
    session_factory: Callable[..., Any] | None = None,
    memberships: MembershipResolver | None = None,
    research_service: RuntimeResearchService | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> FastAPI:
    """Create only AgentCore's private health and invocation endpoints."""

    _validate(settings)
    if memberships is None or research_service is None:
        memberships, research_service = _compose_services(settings, session_factory=session_factory)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return {"status": "healthy"}

    @app.post("/invocations", response_model=AgentCoreResult)
    def invoke(payload: AgentCoreInvocation) -> AgentCoreResult:
        started = monotonic()
        correlation_id = str(payload.correlation_id)
        user = _resolve_user(memberships, payload, settings)
        if user is None:
            logger.warning(
                "agentcore_authorization_denied",
                extra={
                    "event": "agentcore_authorization_denied",
                    "component": "agentcore_runtime",
                    "correlation_id": correlation_id,
                    "authorization": "denied",
                },
            )
            return AgentCoreResult.from_result(
                _error_result(payload.question, AgenticRagStatus.AUTHORIZATION_ERROR, "permission_denied")
            )

        logger.info(
            "agentcore_authorization_accepted",
            extra={
                "event": "agentcore_authorization_accepted",
                "component": "agentcore_runtime",
                "correlation_id": correlation_id,
                "authorization": "accepted",
            },
        )
        cancellation = Event()
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="novamind-agentcore")
        try:
            future = executor.submit(
                research_service.research,
                payload.question,
                user,
                cancel_event=cancellation,
            )
            result = future.result(timeout=settings.agentcore_execution_timeout_seconds)
        except TimeoutError:
            cancellation.set()
            result = _error_result(
                payload.question,
                AgenticRagStatus.AGENT_ERROR,
                "agentcore_deadline_exceeded",
            )
        except Exception:
            result = _error_result(
                payload.question,
                AgenticRagStatus.AGENT_ERROR,
                "agentcore_runtime_unavailable",
            )
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        logger.info(
            "agentcore_research_completed",
            extra={
                "event": "agentcore_research_completed",
                "component": "agentcore_runtime",
                "correlation_id": correlation_id,
                "agent_status": result.status.value,
                "retrieval_status": result.error_code or result.status.value,
                "evidence_count": len(result.evidence),
                "citation_count": len(result.citations),
                "model_id": settings.bedrock_model_id,
                "latency_ms": round((monotonic() - started) * 1_000),
            },
        )
        return AgentCoreResult.from_result(result)

    return app


def _compose_services(
    settings: Settings,
    *,
    session_factory: Callable[..., Any] | None,
) -> tuple[MembershipResolver, RuntimeResearchService]:
    if session_factory is None:
        import boto3

        session_factory = boto3.Session
    try:
        session = session_factory(region_name=settings.aws_region)
        dynamodb = session.client(
            "dynamodb",
            region_name=settings.aws_region,
            config=BotocoreConfig(
                connect_timeout=2,
                read_timeout=3,
                retries={"total_max_attempts": 2, "mode": "standard"},
            ),
        )
        retrieval_client = session.client(
            "bedrock-agent-runtime",
            region_name=settings.aws_region,
            config=BotocoreConfig(
                connect_timeout=settings.bedrock_connect_timeout_seconds,
                read_timeout=settings.bedrock_read_timeout_seconds,
                retries={"total_max_attempts": settings.bedrock_max_attempts, "mode": "standard"},
            ),
        )
        cloudwatch = session.client(
            "cloudwatch",
            region_name=settings.aws_region,
            config=BotocoreConfig(
                connect_timeout=2,
                read_timeout=3,
                retries={"total_max_attempts": 1, "mode": "standard"},
            ),
        )
    except Exception as exc:
        raise RuntimeError("AgentCore runtime AWS clients are unavailable.") from exc

    memberships = DynamoDbMembershipRepository(
        client=dynamodb,
        table_name=settings.membership_table_name,
        record_factory=lambda record: record,
    )
    lifecycle = DynamoDbLifecycleRepository(
        client=dynamodb,
        table_name=settings.document_lifecycle_table_name,
    )
    rag_telemetry = CloudWatchRagTelemetry(cloudwatch)
    retriever = KnowledgeBaseRetriever(
        settings=settings,
        client=retrieval_client,
        lifecycle_lookup=lifecycle.get,
        telemetry=rag_telemetry,
    )
    return memberships, AgenticRagResearchService(
        settings=settings,
        retriever=retriever,
        telemetry=rag_telemetry,
        scope_repository=DocumentRepository(
            client=dynamodb, table_name=settings.document_lifecycle_table_name,
        ),
    )


def _resolve_user(
    memberships: MembershipResolver,
    payload: AgentCoreInvocation,
    settings: Settings,
) -> Any | None:
    if payload.issuer != settings.cognito_issuer:
        return None
    try:
        record = memberships.resolve(payload.subject, payload.issuer)
        if not isinstance(record, DynamoMembershipRecord):
            return None
        return authenticated_user_from_membership_record(record, settings)
    except Exception:
        return None


def _validate(settings: Settings) -> None:
    required = (
        settings.aws_region,
        settings.bedrock_model_id,
        settings.knowledge_base_id,
        settings.cognito_app_client_id,
        settings.cognito_issuer,
        settings.membership_table_name,
        settings.document_lifecycle_table_name,
    )
    if (
        not settings.auth_enabled
        or not settings.rag_enabled
        or not settings.agentic_rag_enabled
        or settings.agentcore_execution_timeout_seconds >= settings.agentcore_invocation_timeout_seconds
        or not all(required)
    ):
        raise RuntimeError("AgentCore runtime is not securely configured.")


def _error_result(question: str, status: AgenticRagStatus, code: str) -> Any:
    from rag.agentic import AgenticRagResult

    return AgenticRagResult(status=status, question=question, error_code=code)
