"""Offline contracts for the optional, private AgentCore Runtime integration."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient

from agentcore_contract import AgentCoreResult
from agentcore_invoker import AgentCoreResearchService, create_agentcore_runtime_client
from agentcore_runtime import create_agentcore_runtime_app
from auth.dynamodb_membership import DynamoMembershipRecord
from auth.models import AuthenticatedUser, Role, TenantMembership, VerifiedIdentity
from config import Settings
from logging_config import JsonFormatter
from rag.agentic import AgenticRagResult, AgenticRagStatus, EvidenceItem, VerifiedPrincipal
from rag.models import CitationReference, TrustedAccessContext

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNTIME_ARN = "arn:aws:bedrock-agentcore:us-east-1:357001292388:runtime/AgentCoreRuntime"
ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool"
CORRELATION_ID = UUID("d7d2ab3d-a327-460d-99e9-e9af03636f8f")


def _settings(**overrides: Any) -> Settings:
    values = {
        "auth_enabled": True,
        "rag_enabled": True,
        "agentic_rag_enabled": True,
        "bedrock_model_id": "us.amazon.nova-2-lite-v1:0",
        "knowledge_base_id": "KB12345678",
        "cognito_app_client_id": "offline-client",
        "cognito_issuer": ISSUER,
        "membership_table_name": "ai-agent-novamind-memberships-dev",
        "document_lifecycle_table_name": "ai-agent-novamind-documents-dev",
        "agentcore_enabled": True,
        "agentcore_runtime_arn": RUNTIME_ARN,
    }
    values.update(overrides)
    return Settings(**values)


def _user() -> AuthenticatedUser:
    context = TrustedAccessContext(tenant_id="tenant-a", principal_id="subject-a", owner_id="owner-a")
    return AuthenticatedUser(
        identity=VerifiedIdentity("subject-a", ISSUER, "offline-client", frozenset({Role.USER})),
        principal=VerifiedPrincipal(context, authenticated=True, issuer=ISSUER),
        membership=TenantMembership(
            tenant_id="tenant-a",
            owner_id="owner-a",
            subject="subject-a",
            issuer=ISSUER,
            tenant_scopes=frozenset({"tenant-a"}),
            role=Role.USER,
        ),
    )


class _Body:
    def __init__(self, value: bytes) -> None:
        self.value = value
        self.read_sizes: list[int] = []

    def read(self, size: int) -> bytes:
        self.read_sizes.append(size)
        return self.value


class _RuntimeClient:
    def __init__(self, response: dict[str, Any] | None = None, error: Exception | None = None) -> None:
        self.response = response or {}
        self.error = error
        self.requests: list[dict[str, Any]] = []

    def invoke_agent_runtime(self, **request: Any) -> dict[str, Any]:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return self.response


class _Memberships:
    def __init__(self, record: DynamoMembershipRecord | None) -> None:
        self.record = record
        self.requests: list[tuple[str, str]] = []

    def resolve(self, subject: str, issuer: str) -> DynamoMembershipRecord | None:
        self.requests.append((subject, issuer))
        return self.record


class _Research:
    def __init__(self, result: AgenticRagResult) -> None:
        self.result = result
        self.requests: list[tuple[str, AuthenticatedUser]] = []

    def research(self, question: str, user: AuthenticatedUser, **_: Any) -> AgenticRagResult:
        self.requests.append((question, user))
        return self.result


def _record() -> DynamoMembershipRecord:
    return DynamoMembershipRecord(
        issuer=ISSUER,
        subject="subject-a",
        tenant_id="tenant-a",
        owner_id="owner-a",
        role="User",
        status="ACTIVE",
        version=5,
        updated_at="2026-11-24T00:00:00Z",
        tenant_scopes=frozenset({"tenant-a"}),
        administrative_permissions=frozenset(),
    )


def _success(question: str = "Private question") -> AgenticRagResult:
    evidence = EvidenceItem(
        marker="[[RAGP1]]",
        passage_id="passage-1",
        text="Approved evidence",
        document_id="document-1",
        title="Approved document",
        source_location=None,
        page_number=None,
        score=0.9,
    )
    return AgenticRagResult(
        status=AgenticRagStatus.SUCCESS,
        question=question,
        answer="Grounded answer [[RAGP1]].",
        evidence=(evidence,),
        citations=(CitationReference(passage_id="passage-1", document_id="document-1"),),
    )


def test_lambda_bridge_sends_only_strict_internal_payload_and_never_falls_back() -> None:
    wire = AgentCoreResult.from_result(_success()).model_dump_json().encode("utf-8")
    body = _Body(wire)
    client = _RuntimeClient({"contentType": "application/json", "response": body})
    service = AgentCoreResearchService(
        settings=_settings(),
        client=client,
        correlation_factory=lambda: CORRELATION_ID,
    )

    result = service.research("Private question", _user())

    assert result.status is AgenticRagStatus.SUCCESS
    assert len(client.requests) == 1
    request = client.requests[0]
    assert request["agentRuntimeArn"] == RUNTIME_ARN
    assert request["runtimeSessionId"] == str(CORRELATION_ID)
    assert request["contentType"] == "application/json"
    assert request["accept"] == "application/json"
    payload = json.loads(request["payload"])
    assert payload == {
        "issuer": ISSUER,
        "subject": "subject-a",
        "question": "Private question",
        "correlation_id": str(CORRELATION_ID),
    }
    assert "tenant_id" not in payload
    assert "owner_id" not in payload
    assert body.read_sizes == [_settings().agentcore_max_response_bytes + 1]


def test_lambda_bridge_returns_sanitized_error_without_retry_or_direct_rag_fallback() -> None:
    client = _RuntimeClient(error=RuntimeError("service failure"))
    service = AgentCoreResearchService(
        settings=_settings(),
        client=client,
        correlation_factory=lambda: CORRELATION_ID,
    )

    result = service.research("Private question", _user())

    assert result.status is AgenticRagStatus.AGENT_ERROR
    assert result.error_code == "agentcore_runtime_unavailable"
    assert len(client.requests) == 1


def test_agentcore_runtime_rehydrates_fresh_membership_and_never_trusts_payload_scope() -> None:
    memberships = _Memberships(_record())
    research = _Research(_success())
    app = create_agentcore_runtime_app(
        _settings(),
        memberships=memberships,
        research_service=research,
    )

    response = TestClient(app).post(
        "/invocations",
        json={
            "issuer": ISSUER,
            "subject": "subject-a",
            "question": "Private question",
            "correlation_id": str(CORRELATION_ID),
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert memberships.requests == [("subject-a", ISSUER)]
    assert research.requests[0][1].principal.access_context.tenant_id == "tenant-a"
    assert research.requests[0][1].principal.access_context.owner_id == "owner-a"


def test_agentcore_runtime_rejects_scope_injection_and_missing_membership_before_research() -> None:
    memberships = _Memberships(None)
    research = _Research(_success())
    app = create_agentcore_runtime_app(
        _settings(),
        memberships=memberships,
        research_service=research,
    )
    client = TestClient(app)
    base = {
        "issuer": ISSUER,
        "subject": "subject-a",
        "question": "Private question",
        "correlation_id": str(CORRELATION_ID),
    }

    injected = client.post("/invocations", json={**base, "owner_id": "attacker"})
    missing = client.post("/invocations", json=base)

    assert injected.status_code == 422
    assert missing.status_code == 200
    assert missing.json()["status"] == "authorization_error"
    assert missing.json()["error_code"] == "permission_denied"
    assert memberships.requests == [("subject-a", ISSUER)]
    assert research.requests == []


def test_agentcore_runtime_rejects_inactive_membership_before_retrieval() -> None:
    memberships = _Memberships(replace(_record(), status="DISABLED"))
    research = _Research(_success())
    app = create_agentcore_runtime_app(
        _settings(),
        memberships=memberships,
        research_service=research,
    )

    response = TestClient(app).post(
        "/invocations",
        json={
            "issuer": ISSUER,
            "subject": "subject-a",
            "question": "Private question",
            "correlation_id": str(CORRELATION_ID),
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "authorization_error"
    assert research.requests == []


def test_agentcore_client_is_bounded_and_has_no_automatic_retries() -> None:
    calls: list[dict[str, Any]] = []

    class _Session:
        def client(self, service: str, **kwargs: Any) -> object:
            calls.append({"service": service, **kwargs})
            return object()

    create_agentcore_runtime_client(_settings(), session_factory=lambda **_: _Session())

    assert calls[0]["service"] == "bedrock-agentcore"
    assert calls[0]["config"].connect_timeout == 2
    assert calls[0]["config"].read_timeout == 20
    assert calls[0]["config"].retries["total_max_attempts"] == 1
    assert _settings().agentcore_execution_timeout_seconds < _settings().agentcore_invocation_timeout_seconds
    assert Settings().agentcore_enabled is False


def test_agentcore_docker_contract_is_arm64_offline_and_private() -> None:
    dockerfile = (PROJECT_ROOT / "Dockerfile.agentcore").read_text(encoding="utf-8")
    requirements = (PROJECT_ROOT / "requirements-agentcore.lock").read_text(encoding="utf-8")

    assert "TARGETARCH" in dockerfile
    assert 'test "${TARGETARCH}" = "arm64"' in dockerfile
    assert '"--port", "8080"' in dockerfile
    assert "--no-index" in dockerfile
    assert "--no-access-log" in dockerfile
    assert "requirements-lambda.lock" in requirements
    assert "--platform linux/arm64" in dockerfile


def test_agentcore_structured_telemetry_excludes_unapproved_extra_values() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        "novamind",
        20,
        __file__,
        1,
        "agentcore_research_completed",
        (),
        None,
    )
    record.correlation_id = str(CORRELATION_ID)
    record.question = "private question"
    record.authorization = "accepted"
    rendered = formatter.format(record)

    assert "agentcore_research_completed" in rendered
    assert str(CORRELATION_ID) in rendered
    assert "private question" not in rendered
    assert "token" not in rendered
