"""Offline contracts for the full authenticated Lambda application runtime."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import scripts.build_phase3_application_lambda as application_builder
from auth.models import AuthenticatedUser, Role, TenantMembership, VerifiedIdentity
from auth.route_manifest import build_route_manifest
from config import Settings
from ingestion.client import create_s3_client
from ingestion.dynamodb_lifecycle import DynamoDbLifecycleRepository, LifecycleRepositoryError
from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState
from lambda_adapter import ApiGatewayV2Adapter
from main import create_app
from rag.agentic import AgenticRagResearchService, AgenticRagStatus, VerifiedPrincipal
from rag.client import create_bedrock_agent_runtime_client
from rag.models import RetrievalQuery, RetrievalStatus, TrustedAccessContext
from rag.service import KnowledgeBaseRetriever
from runtime_app import RuntimeConfigurationError, create_runtime_app
from scripts.build_phase3_application_lambda import (
    ARCHIVE_NAME,
    LOCK_FILE,
    SOURCE_MODULES,
    SOURCE_PACKAGES,
    _remove_dependency_test_suites,
    _validate_build_environment,
    build_archive,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FakeDynamoDb:
    def __init__(self, response: dict[str, Any] | None = None, error: Exception | None = None) -> None:
        self.response = response or {}
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def get_item(self, **request: Any) -> dict[str, Any]:
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        return self.response


class FakeSession:
    def __init__(self) -> None:
        self.dynamodb = FakeDynamoDb()
        self.retrieval = object()
        self.calls: list[tuple[str, str, Any]] = []

    def client(self, service: str, *, region_name: str, config: Any | None = None) -> object:
        self.calls.append((service, region_name, config))
        return self.dynamodb if service == "dynamodb" else self.retrieval


def _runtime_settings(**overrides: Any) -> Settings:
    values = {
        "auth_enabled": True,
        "rag_enabled": True,
        "agentic_rag_enabled": True,
        "cognito_jwks_refresh_enabled": True,
        "bedrock_model_id": "offline-model",
        "knowledge_base_id": "KB12345678",
        "cognito_region": "us-east-1",
        "cognito_user_pool_id": "us-east-1_TestPool",
        "cognito_app_client_id": "offline-client",
        "cognito_issuer": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool",
        "membership_table_name": "ai-agent-novamind-memberships-dev",
        "document_lifecycle_table_name": "ai-agent-novamind-documents-dev",
        "cors_origins": ("https://app.example.test",),
    }
    values.update(overrides)
    return Settings(**values)


def _event(
    method: str,
    path: str,
    *,
    body: str = "",
    headers: dict[str, str] | None = None,
    query: str = "",
) -> dict[str, Any]:
    return {
        "version": "2.0",
        "rawPath": path,
        "rawQueryString": query,
        "headers": {"host": "api.example.test", "x-forwarded-proto": "https", **(headers or {})},
        "requestContext": {
            "http": {
                "method": method,
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.1",
            }
        },
        "body": body,
        "isBase64Encoded": False,
    }


def _authenticated_user(settings: Settings) -> AuthenticatedUser:
    context = TrustedAccessContext("tenant-a", "subject-a", "owner-a")
    return AuthenticatedUser(
        identity=VerifiedIdentity(
            "subject-a", settings.cognito_issuer, "offline-client", frozenset({Role.USER})
        ),
        principal=VerifiedPrincipal(context, authenticated=True, issuer=settings.cognito_issuer),
        membership=TenantMembership(
            tenant_id="tenant-a",
            owner_id="owner-a",
            subject="subject-a",
            issuer=settings.cognito_issuer,
            tenant_scopes=frozenset({"tenant-a"}),
        ),
    )


def test_api_gateway_v2_adapter_serializes_health_and_protected_errors() -> None:
    app = create_runtime_app(_runtime_settings(), session_factory=lambda **_: FakeSession())
    adapter = ApiGatewayV2Adapter(app)

    health = adapter(_event("GET", "/health"), object())
    protected = adapter(
        _event(
            "POST",
            "/private/research",
            body='{"question":"private"}',
            headers={"content-type": "application/json"},
        ),
        object(),
    )

    assert health["statusCode"] == 200
    assert json.loads(health["body"]) == {"status": "healthy"}
    assert health["isBase64Encoded"] is False
    assert protected["statusCode"] == 401
    assert "token" not in protected["body"].lower()
    assert adapter(_event("GET", "/docs"), object())["statusCode"] == 404


def test_api_gateway_v2_adapter_handles_cors_and_rejects_malformed_events() -> None:
    adapter = ApiGatewayV2Adapter(
        create_app(_runtime_settings(), serve_frontend=False, enable_api_docs=False)
    )
    response = adapter(
        _event(
            "OPTIONS",
            "/private/research",
            headers={
                "origin": "https://app.example.test",
                "access-control-request-method": "POST",
                "access-control-request-headers": "authorization,content-type",
            },
        ),
        object(),
    )
    assert response["statusCode"] == 200
    assert response["headers"]["access-control-allow-origin"] == "https://app.example.test"
    malformed = adapter({"version": "1.0"}, object())
    assert malformed["statusCode"] == 400
    assert "invalid_request" in malformed["body"]


def test_runtime_composition_fails_closed_and_uses_execution_role_chain() -> None:
    with pytest.raises(RuntimeConfigurationError):
        create_runtime_app(Settings(), session_factory=lambda **_: pytest.fail("client constructed"))

    session = FakeSession()
    factory_calls: list[dict[str, Any]] = []

    def session_factory(**kwargs: Any) -> FakeSession:
        factory_calls.append(kwargs)
        return session

    app = create_runtime_app(_runtime_settings(), session_factory=session_factory)
    paths = {entry.path for entry in build_route_manifest(app)}
    assert factory_calls == [{"region_name": "us-east-1"}]
    assert [call[:2] for call in session.calls] == [
        ("dynamodb", "us-east-1"),
        ("bedrock-agent", "us-east-1"),
        ("cloudwatch", "us-east-1"),
        ("bedrock-agent-runtime", "us-east-1"),
    ]
    assert session.calls[0][2].connect_timeout == 2
    assert session.calls[0][2].read_timeout == 3
    assert session.calls[0][2].retries["total_max_attempts"] == 2
    for index in (1, 2):
        assert session.calls[index][2].connect_timeout == 2
        assert session.calls[index][2].read_timeout == 3
        assert session.calls[index][2].retries["total_max_attempts"] == 1
    assert session.calls[3][2].connect_timeout == 3
    assert session.calls[3][2].read_timeout == 25
    assert session.calls[3][2].retries["total_max_attempts"] == 2
    assert "/private/research" in paths
    assert "/docs" not in paths
    assert "/openapi.json" not in paths
    assert "/static" not in paths


def test_aws_client_factories_do_not_select_local_profiles() -> None:
    calls: list[dict[str, Any]] = []
    session = FakeSession()

    def session_factory(**kwargs: Any) -> FakeSession:
        calls.append(kwargs)
        return session

    settings = Settings(aws_region="us-east-1")
    create_bedrock_agent_runtime_client(settings, session_factory=session_factory)
    create_s3_client(settings, session_factory=session_factory)
    assert calls == [{"region_name": "us-east-1"}, {"region_name": "us-east-1"}]


def test_agentic_rag_uses_authenticated_retrieval_and_fresh_lifecycle() -> None:
    class RetrieveClient:
        def retrieve(self, **_: Any) -> dict[str, Any]:
            return {
                "retrievalResults": [
                    {
                        "content": {"text": "Trusted evidence."},
                        "metadata": {
                            "document_id": "document-1",
                            "tenant_id": "tenant-a",
                            "owner_id": "owner-a",
                            "document_status": "authorized",
                        },
                        "location": {"type": "S3", "s3Location": {"uri": "s3://private/document-1"}},
                    }
                ]
            }

    class Agent:
        def __init__(
            self,
            *,
            model: Any,
            tools: list[Any],
            system_prompt: str,
        ) -> None:
            self.tools = tools

        def __call__(self, _: str, *, limits: dict[str, int]) -> Any:
            self.tools[0]("evidence")
            return type("Response", (), {"content": "Grounded [[RAGP1]].", "stop_reason": "end_turn"})()

    settings = _runtime_settings(rag_max_tool_calls=1, rag_max_query_chars=100)
    record = DocumentLifecycleRecord(
        document_id="document-1",
        tenant_id="tenant-a",
        owner_id="owner-a",
        state=DocumentLifecycleState.AUTHORIZED,
        version=1,
    )
    user = _authenticated_user(settings)
    retriever = KnowledgeBaseRetriever(
        settings=settings, client=RetrieveClient(), lifecycle_lookup=lambda _: record
    )
    service = AgenticRagResearchService(
        settings=settings,
        retriever=retriever,
        model_factory=lambda **_: object(),
        agent_factory=Agent,
        tool_decorator=lambda function: function,
    )

    assert service.research("question", user).status is AgenticRagStatus.SUCCESS
    unavailable = KnowledgeBaseRetriever(settings=settings, client=RetrieveClient()).retrieve(
        RetrievalQuery(text="question"), user
    )
    assert unavailable.status is RetrievalStatus.AUTHORIZATION_ERROR


def test_lifecycle_repository_reads_fresh_consistent_authoritative_state() -> None:
    item = {
        "document_id": {"S": "document-1"},
        "tenant_id": {"S": "tenant-a"},
        "owner_id": {"S": "owner-a"},
        "state": {"S": "authorized"},
        "version": {"N": "4"},
    }
    client = FakeDynamoDb({"Item": item})
    repository = DynamoDbLifecycleRepository(client=client, table_name="documents")

    record = repository.get("document-1")

    assert record is not None
    assert record.state is DocumentLifecycleState.AUTHORIZED
    assert record.version == 4
    assert client.calls == [
        {
            "TableName": "documents",
            "Key": {"document_id": {"S": "document-1"}},
            "ConsistentRead": True,
        }
    ]


def test_lifecycle_repository_rejects_mismatch_malformed_and_failures() -> None:
    mismatched = FakeDynamoDb(
        {
            "Item": {
                "document_id": {"S": "document-2"},
                "tenant_id": {"S": "tenant-a"},
                "owner_id": {"S": "owner-a"},
                "state": {"S": "authorized"},
                "version": {"N": "1"},
            }
        }
    )
    assert DynamoDbLifecycleRepository(client=mismatched, table_name="documents").get("document-1") is None
    assert DynamoDbLifecycleRepository(client=FakeDynamoDb(), table_name="documents").get("unknown") is None
    with pytest.raises(LifecycleRepositoryError):
        DynamoDbLifecycleRepository(
            client=FakeDynamoDb(error=RuntimeError("private detail")),
            table_name="documents",
        ).get("document-1")


def test_full_application_template_is_separate_gated_and_least_privilege() -> None:
    template = (
        PROJECT_ROOT / "infra" / "cloudformation" / "phase3" / "ai-agent-novamind-application-dev.yaml"
    ).read_text(encoding="utf-8")
    assert "FULL-APP-APPROVED" in template
    assert "Handler: lambda_application.handler" in template
    assert "ReservedConcurrentExecutions" not in template
    assert "RouteKey: GET /health" in template
    assert "RouteKey: POST /private/research" in template
    assert "RouteKey: OPTIONS /private/research" in template
    assert "RouteKey: GET /private/admin/status" in template
    assert "RouteKey: GET /private/admin/research-metrics" in template
    for protected_route in (
        "POST /private/documents",
        "GET /private/documents",
        "GET /private/documents/{document_id}",
        "GET /private/documents/uploads/{request_id}",
    ):
        assert (
            f"RouteKey: {protected_route}\n"
            "      AuthorizationType: JWT\n"
            "      AuthorizerId: !Ref CognitoJwtAuthorizer"
        ) in template
    for forbidden in (
        "/chat",
        "RouteKey: GET /research",
        "RouteKey: POST /private/admin",
    ):
        assert forbidden not in template
    for action in (
        "logs:CreateLogStream",
        "logs:PutLogEvents",
        "dynamodb:GetItem",
        "dynamodb:DescribeTable",
        "bedrock:Retrieve",
        "bedrock:GetKnowledgeBase",
        "bedrock:InvokeModel",
        "bedrock:InvokeModelWithResponseStream",
        "cloudwatch:GetMetricData",
        "cloudwatch:PutMetricData",
    ):
        assert action in template
    assert "logs:CreateLogGroup" not in template
    assert "Action: '*'" not in template
    assert template.count('Resource: "*"') == 2
    assert "cloudwatch:namespace: NovaMindAI/Research" in template
    assert "Default: ai-agent-novamind" in template


def test_full_lambda_lock_and_builder_are_offline_and_linux_only(tmp_path: Path) -> None:
    requirements = [
        line.strip()
        for line in LOCK_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert requirements
    assert all("==" in requirement for requirement in requirements)
    assert all(
        not any(marker in requirement for marker in (">", "<", "~=", "@ http"))
        for requirement in requirements
    )
    assert ARCHIVE_NAME == "ai-agent-novamind-application-dev.zip"
    assert "admin_monitoring.py" in SOURCE_MODULES
    assert "lambda_application.py" in SOURCE_MODULES
    assert SOURCE_PACKAGES == ("auth", "rag", "ingestion")

    builder = (PROJECT_ROOT / "scripts" / "build_phase3_application_lambda.py").read_text(encoding="utf-8")
    for required in (
        "--no-index",
        "--only-binary=:all:",
        "--platform=manylinux2014_x86_64",
        "--python-version=3.12",
        "--abi=cp312",
    ):
        assert required in builder
    for forbidden in ("aws ", "boto3", "upload", "deploy", "profile_name"):
        assert forbidden not in builder.lower()
    with pytest.raises(FileNotFoundError):
        build_archive(tmp_path / "missing-wheelhouse", tmp_path / "output")


def test_full_lambda_builder_rejects_windows_marker_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(application_builder.sys, "platform", "win32")

    with pytest.raises(RuntimeError, match="Linux x86_64 Python 3.12"):
        _validate_build_environment()


def test_full_lambda_builder_removes_dependency_test_suites(tmp_path: Path) -> None:
    dependency_test = tmp_path / "referencing" / "tests" / "test_core.py"
    dependency_test.parent.mkdir(parents=True)
    dependency_test.write_text("test fixture", encoding="utf-8")
    runtime_file = tmp_path / "referencing" / "_core.py"
    runtime_file.write_text("runtime dependency", encoding="utf-8")

    _remove_dependency_test_suites(tmp_path)

    assert not dependency_test.parent.exists()
    assert runtime_file.is_file()
