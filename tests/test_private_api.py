"""Offline security tests for Phase 3B protected API routes."""

from __future__ import annotations

import base64
import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.utils import base64url_encode

from auth.jwks import StaticJwksProvider
from auth.models import AuthenticatedUser, MembershipStatus, Permission, TenantMembership
from auth.service import AuthenticationService
from config import Settings
from ingestion.models import IngestionResult, IngestionStatus, StoredDocument
from main import create_app
from rag.agentic import AgenticRagResult, AgenticRagStatus


class Memberships:
    def __init__(self, membership: TenantMembership | None = None) -> None:
        self.membership = membership

    def resolve(self, subject: str, issuer: str) -> TenantMembership | None:
        if self.membership is None or self.membership.subject != subject or self.membership.issuer != issuer:
            return None
        return self.membership


class FakeResearchService:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, AuthenticatedUser]] = []

    def research(self, question: str, user: AuthenticatedUser) -> AgenticRagResult:
        self.calls.append((question, user))
        if self.error is not None:
            raise self.error
        return AgenticRagResult(
            status=AgenticRagStatus.SUCCESS,
            question=question,
            answer="Grounded private answer.",
        )


class FakeDocumentService:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def ingest(self, **kwargs: Any) -> IngestionResult:
        self.calls.append(kwargs)
        return IngestionResult(
            status=IngestionStatus.SUCCESS,
            document=StoredDocument(
                document_id="document-1",
                document_key="private/tenants/tenant-a/owners/owner-a/secret.txt",
                metadata_key="private/tenants/tenant-a/owners/owner-a/secret.txt.metadata.json",
            ),
        )


class FakeMonitoringService:
    def __init__(self, *, fail_record: bool = False) -> None:
        self.fail_record = fail_record
        self.recorded: list[tuple[bool, int]] = []

    def status(self) -> dict[str, Any]:
        return {
            "application": {"status": "healthy"},
            "dependencies": [{"name": "knowledge_base", "status": "healthy"}],
        }

    def research_metrics(self, window: str = "1h") -> dict[str, Any]:
        return {"available": False}

    def record_research(self, *, successful: bool, latency_ms: int) -> None:
        if self.fail_record:
            raise RuntimeError("telemetry unavailable")
        self.recorded.append((successful, latency_ms))


def _settings(**overrides: Any) -> Settings:
    values = {
        "auth_enabled": True,
        "cognito_region": "us-east-1",
        "cognito_user_pool_id": "us-east-1_TestPool",
        "cognito_app_client_id": "local-test-client",
        "cognito_issuer": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool",
        "rag_enabled": True,
        "agentic_rag_enabled": True,
        "ingestion_enabled": True,
        "max_document_bytes": 1_000,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def auth_material() -> tuple[AuthenticationService, Any, Any]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.public_key().public_numbers()
    jwks = {
        "keys": [
            {
                "kid": "local-test-key",
                "kty": "RSA",
                "alg": "RS256",
                "use": "sig",
                "n": base64url_encode(numbers.n.to_bytes(256, "big")).decode(),
                "e": base64url_encode(numbers.e.to_bytes(3, "big")).decode(),
            },
        ],
    }
    memberships = Memberships(
        TenantMembership(
            tenant_id="tenant-a",
            owner_id="owner-a",
            subject="subject-a",
            issuer="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool",
            tenant_scopes=frozenset({"tenant-a"}),
            administrative_permissions=frozenset({Permission.MONITORING}),
        )
    )
    service = AuthenticationService(
        settings=_settings(),
        jwks=StaticJwksProvider(jwks),
        memberships=memberships,
    )
    return service, key, memberships


def _claims(*, groups: list[str] | None = None, **updates: Any) -> dict[str, Any]:
    now = int(time.time())
    claims = {
        "iss": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool",
        "client_id": "local-test-client",
        "token_use": "access",
        "sub": "subject-a",
        "iat": now,
        "exp": now + 300,
        "cognito:groups": groups or ["User"],
    }
    claims.update(updates)
    return claims


def _token(key: Any, *, groups: list[str] | None = None, **updates: Any) -> str:
    return jwt.encode(
        _claims(groups=groups, **updates),
        key,
        algorithm="RS256",
        headers={"kid": "local-test-key"},
    )


def _client(
    auth: AuthenticationService,
    *,
    settings: Settings | None = None,
    research: FakeResearchService | None = None,
    documents: FakeDocumentService | None = None,
    monitoring: FakeMonitoringService | None = None,
) -> TestClient:
    return TestClient(
        create_app(
            settings or _settings(),
            authentication_service=auth,
            private_research_service=research or FakeResearchService(),
            private_document_service=documents or FakeDocumentService(),
            private_monitoring_service=monitoring,
        ),
        raise_server_exceptions=False,
    )


def test_private_routes_require_a_valid_bearer_token(auth_material: Any) -> None:
    auth, key, _ = auth_material
    client = _client(auth)
    assert client.post("/private/research", json={"question": "private"}).status_code == 401
    assert (
        client.post(
            "/private/research",
            json={"question": "private"},
            headers={"Authorization": "Bearer malformed"},
        ).status_code
        == 401
    )
    forged = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for token in (
        _token(key, exp=1),
        _token(key, token_use="id"),
        jwt.encode(_claims(), forged, algorithm="RS256", headers={"kid": "local-test-key"}),
    ):
        response = client.post(
            "/private/research",
            json={"question": "private"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 401
        assert token not in response.text


def test_private_research_uses_verified_server_identity(auth_material: Any) -> None:
    auth, key, _ = auth_material
    research = FakeResearchService()
    response = _client(auth, research=research).post(
        "/private/research",
        json={"question": "approved evidence"},
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 200
    assert response.json()["answer"] == "Grounded private answer."
    context = research.calls[0][1].principal.access_context
    assert context.tenant_id == "tenant-a"
    assert context.owner_id == "owner-a"
    assert context.principal_id == "subject-a"


def test_owner_and_tenant_spoofing_are_rejected(auth_material: Any) -> None:
    auth, key, _ = auth_material
    research = FakeResearchService()
    documents = FakeDocumentService()
    client = _client(auth, research=research, documents=documents)
    headers = {"Authorization": f"Bearer {_token(key)}"}

    research_response = client.post(
        "/private/research",
        json={"question": "private", "tenant_id": "tenant-b", "owner_id": "owner-b"},
        headers=headers,
    )
    document_response = client.post(
        "/private/documents",
        json={
            "filename": "note.txt",
            "content_base64": base64.b64encode(b"private").decode(),
            "request_id": "550e8400-e29b-41d4-a716-446655440000",
            "owner_id": "owner-b",
        },
        headers=headers,
    )

    assert research_response.status_code == 422
    assert document_response.status_code == 422
    assert research.calls == []
    assert documents.calls == []


def test_document_upload_hides_private_storage_keys(auth_material: Any) -> None:
    auth, key, _ = auth_material
    documents = FakeDocumentService()
    response = _client(auth, documents=documents).post(
        "/private/documents",
        json={
            "filename": "note.txt",
            "content_base64": base64.b64encode(b"private").decode(),
            "request_id": "550e8400-e29b-41d4-a716-446655440000",
            "content_type": "text/plain",
        },
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 201
    assert response.json() == {"status": "success", "document_id": "document-1", "error": None}
    assert "secret.txt" not in response.text
    context = documents.calls[0]["access_context"]
    assert context.tenant_id == "tenant-a"
    assert context.owner_id == "owner-a"


def test_admin_access_is_role_and_tenant_scoped(auth_material: Any) -> None:
    auth, key, _ = auth_material
    monitoring = FakeMonitoringService()
    client = _client(auth, monitoring=monitoring)
    user = client.get(
        "/private/admin/status",
        headers={"Authorization": f"Bearer {_token(key)}"},
    )
    admin = client.get(
        "/private/admin/status",
        headers={"Authorization": f"Bearer {_token(key, groups=['Admin'])}"},
    )
    metrics = client.get(
        "/private/admin/research-metrics",
        headers={"Authorization": f"Bearer {_token(key, groups=['Admin'])}"},
    )

    assert user.status_code == 403
    assert admin.status_code == 200
    assert admin.json()["application"] == {"status": "healthy"}
    assert metrics.status_code == 200
    assert metrics.json() == {"available": False}
    assert "tenant-a" not in admin.text
    assert "owner-a" not in admin.text


def test_admin_monitoring_requires_membership_permission(auth_material: Any) -> None:
    auth, key, memberships = auth_material
    memberships.membership = TenantMembership(
        tenant_id="tenant-a",
        owner_id="owner-a",
        subject="subject-a",
        issuer="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool",
        tenant_scopes=frozenset({"tenant-a"}),
    )

    response = _client(auth, monitoring=FakeMonitoringService()).get(
        "/private/admin/status",
        headers={"Authorization": f"Bearer {_token(key, groups=['Admin'])}"},
    )

    assert response.status_code == 403


def test_admin_monitoring_requires_an_active_membership(auth_material: Any) -> None:
    auth, key, memberships = auth_material
    memberships.membership = TenantMembership(
        tenant_id="tenant-a",
        owner_id="owner-a",
        subject="subject-a",
        issuer="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool",
        status=MembershipStatus.DISABLED,
        tenant_scopes=frozenset({"tenant-a"}),
        administrative_permissions=frozenset({Permission.MONITORING}),
    )

    response = _client(auth, monitoring=FakeMonitoringService()).get(
        "/private/admin/research-metrics",
        headers={"Authorization": f"Bearer {_token(key, groups=['Admin'])}"},
    )

    assert response.status_code == 403


def test_research_metrics_are_best_effort_and_do_not_change_research_response(auth_material: Any) -> None:
    auth, key, _ = auth_material
    monitoring = FakeMonitoringService()

    response = _client(auth, monitoring=monitoring).post(
        "/private/research",
        json={"question": "approved evidence"},
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 200
    assert len(monitoring.recorded) == 1
    assert monitoring.recorded[0][0] is True
    assert monitoring.recorded[0][1] >= 0


def test_telemetry_failure_cannot_fail_private_research(auth_material: Any) -> None:
    auth, key, _ = auth_material

    response = _client(auth, monitoring=FakeMonitoringService(fail_record=True)).post(
        "/private/research",
        json={"question": "approved evidence"},
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 200


def test_missing_membership_is_forbidden(auth_material: Any) -> None:
    auth, key, memberships = auth_material
    memberships.membership = None
    response = _client(auth).post(
        "/private/research",
        json={"question": "private"},
        headers={"Authorization": f"Bearer {_token(key)}"},
    )
    assert response.status_code == 403


def test_disabled_features_and_missing_auth_service_fail_closed(auth_material: Any) -> None:
    auth, key, _ = auth_material
    headers = {"Authorization": f"Bearer {_token(key)}"}
    rag_disabled = _client(auth, settings=_settings(rag_enabled=False)).post(
        "/private/research",
        json={"question": "private"},
        headers=headers,
    )
    ingestion_disabled = _client(auth, settings=_settings(ingestion_enabled=False)).post(
        "/private/documents",
        json={
            "filename": "note.txt",
            "content_base64": base64.b64encode(b"private").decode(),
            "request_id": "550e8400-e29b-41d4-a716-446655440000",
        },
        headers=headers,
    )
    auth_unavailable = TestClient(create_app(_settings()), raise_server_exceptions=False).post(
        "/private/research",
        json={"question": "private"},
        headers=headers,
    )

    assert rag_disabled.status_code == 503
    assert ingestion_disabled.status_code == 503
    assert auth_unavailable.status_code == 503


def test_private_dependency_failure_is_sanitized(auth_material: Any) -> None:
    auth, key, _ = auth_material
    response = _client(
        auth,
        research=FakeResearchService(error=RuntimeError("private endpoint 10.0.0.1")),
    ).post(
        "/private/research",
        json={"question": "private"},
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 503
    assert "10.0.0.1" not in response.text


def test_legacy_routes_remain_available_without_authentication() -> None:
    client = TestClient(create_app(Settings()))
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 200


class FakeDocumentRepository:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def list_documents(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return {
            "documents": [
                {
                    "document_id": "document-1",
                    "filename": "private-research.txt",
                    "content_type": "text/plain",
                    "size_bytes": 402,
                    "uploaded_at": "2026-11-24T13:30:25Z",
                    "state": "authorized",
                }
            ],
            "next_cursor": None,
        }


def _document_listing_client(
    auth: AuthenticationService,
    repository: FakeDocumentRepository | None = None,
) -> TestClient:
    return TestClient(
        create_app(
            _settings(ingestion_enabled=False),
            authentication_service=auth,
            private_document_repository=repository,
            serve_frontend=False,
        ),
        raise_server_exceptions=False,
    )


def test_document_listing_requires_valid_bearer_token(auth_material: Any) -> None:
    auth, key, _ = auth_material
    repository = FakeDocumentRepository()
    client = _document_listing_client(auth, repository)

    assert client.get("/private/documents").status_code == 401

    forged = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    for token in (
        "malformed",
        _token(key, exp=1),
        _token(key, token_use="id"),
        jwt.encode(
            _claims(),
            forged,
            algorithm="RS256",
            headers={"kid": "local-test-key"},
        ),
    ):
        response = client.get(
            "/private/documents",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 401
        assert token not in response.text

    assert repository.calls == []


@pytest.mark.parametrize("role", ["User", "Admin"])
def test_document_listing_uses_verified_owner_identity(
    auth_material: Any,
    role: str,
) -> None:
    auth, key, _ = auth_material
    repository = FakeDocumentRepository()

    response = _document_listing_client(auth, repository).get(
        "/private/documents",
        params={
            "tenant_id": "foreign-tenant",
            "owner_id": "foreign-owner",
            "limit": 10,
        },
        headers={"Authorization": f"Bearer {_token(key, groups=[role])}"},
    )

    assert response.status_code == 200
    assert len(repository.calls) == 1

    context = repository.calls[0]["context"]
    assert context.tenant_id == "tenant-a"
    assert context.owner_id == "owner-a"
    assert context.principal_id == "subject-a"
    assert repository.calls[0]["limit"] == 10
    assert response.json()["documents"][0]["filename"] == "private-research.txt"


def test_document_listing_requires_membership(auth_material: Any) -> None:
    auth, key, memberships = auth_material
    memberships.membership = None
    repository = FakeDocumentRepository()

    response = _document_listing_client(auth, repository).get(
        "/private/documents",
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 403
    assert repository.calls == []


def test_document_listing_requires_active_membership(auth_material: Any) -> None:
    auth, key, memberships = auth_material
    memberships.membership = TenantMembership(
        tenant_id="tenant-a",
        owner_id="owner-a",
        subject="subject-a",
        issuer="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool",
        status=MembershipStatus.DISABLED,
        tenant_scopes=frozenset({"tenant-a"}),
    )
    repository = FakeDocumentRepository()

    response = _document_listing_client(auth, repository).get(
        "/private/documents",
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 403
    assert repository.calls == []


def test_document_listing_forwards_pagination(auth_material: Any) -> None:
    auth, key, _ = auth_material
    repository = FakeDocumentRepository()
    cursor = "188e6efd-ed5c-4dfe-a658-54c0a240140a"

    response = _document_listing_client(auth, repository).get(
        "/private/documents",
        params={"limit": 5, "cursor": cursor},
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 200
    assert repository.calls[0]["limit"] == 5
    assert repository.calls[0]["cursor"] == cursor


def test_document_listing_validation_errors_are_sanitized(auth_material: Any) -> None:
    auth, key, _ = auth_material
    repository = FakeDocumentRepository(
        error=ValueError("private internal validation detail"),
    )

    response = _document_listing_client(auth, repository).get(
        "/private/documents",
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 422
    assert "private internal validation detail" not in response.text


def test_document_listing_dependency_failure_is_sanitized(auth_material: Any) -> None:
    auth, key, _ = auth_material
    repository = FakeDocumentRepository(
        error=RuntimeError("private DynamoDB endpoint"),
    )

    response = _document_listing_client(auth, repository).get(
        "/private/documents",
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 503
    assert "private DynamoDB endpoint" not in response.text


def test_document_listing_missing_repository_fails_closed(auth_material: Any) -> None:
    auth, key, _ = auth_material

    response = _document_listing_client(auth).get(
        "/private/documents",
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 503


def test_document_listing_rejects_noninteger_limit(auth_material: Any) -> None:
    auth, key, _ = auth_material
    repository = FakeDocumentRepository()

    response = _document_listing_client(auth, repository).get(
        "/private/documents",
        params={"limit": "invalid"},
        headers={"Authorization": f"Bearer {_token(key)}"},
    )

    assert response.status_code == 422
    assert repository.calls == []
