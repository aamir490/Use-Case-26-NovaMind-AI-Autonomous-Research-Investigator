"""Offline Cognito signature, role, and trusted membership regression tests."""

from __future__ import annotations

import time
from typing import Annotated, Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from jwt.utils import base64url_encode

from auth.dependencies import require_admin, require_authenticated, resolve_trusted_principal
from auth.jwks import StaticJwksProvider
from auth.models import Permission, Role, TenantMembership
from auth.service import (
    AuthenticationConfigurationError,
    AuthenticationError,
    AuthenticationService,
    AuthorizationError,
)
from config import Settings


class Memberships:
    def __init__(self, membership: TenantMembership | None = None) -> None:
        self.membership = membership or TenantMembership(
            tenant_id="tenant-a",
            owner_id="owner-a",
            subject="subject-a",
            issuer="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool",
            tenant_scopes=frozenset({"tenant-a"}),
            administrative_permissions=frozenset({Permission.INGESTION_CONTROL, Permission.MONITORING}),
        )
        self.subjects: list[str] = []

    def resolve(self, subject: str, issuer: str) -> TenantMembership | None:
        self.subjects.append(subject)
        if self.membership is not None and self.membership.issuer != issuer:
            return None
        return self.membership


@pytest.fixture
def auth_material() -> tuple[AuthenticationService, Any, Memberships]:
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
    settings = Settings(
        auth_enabled=True,
        cognito_region="us-east-1",
        cognito_user_pool_id="us-east-1_TestPool",
        cognito_app_client_id="local-test-client",
        cognito_issuer="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool",
    )
    memberships = Memberships()
    return (
        AuthenticationService(
            settings=settings,
            jwks=StaticJwksProvider(jwks),
            memberships=memberships,
        ),
        key,
        memberships,
    )


def _claims(**updates: Any) -> dict[str, Any]:
    now = int(time.time())
    claims = {
        "iss": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool",
        "client_id": "local-test-client",
        "token_use": "access",
        "sub": "subject-a",
        "iat": now,
        "exp": now + 300,
        "cognito:groups": ["User"],
    }
    claims.update(updates)
    return claims


def _token(key: Any, claims: dict[str, Any], *, kid: str = "local-test-key") -> str:
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


def test_verified_access_token_creates_server_mapped_principal(auth_material: Any) -> None:
    service, key, memberships = auth_material
    user = service.authenticate(_token(key, _claims(tenant_id="tenant-b", role="Admin")))

    assert user.identity.roles == frozenset({Role.USER})
    assert user.principal.authenticated is True
    assert user.principal.access_context.tenant_id == "tenant-a"
    assert user.principal.access_context.owner_id == "owner-a"
    assert user.principal.access_context.principal_id == "subject-a"
    assert memberships.subjects == ["subject-a"]
    assert user.permits(Permission.PRIVATE_RAG)
    assert not user.permits(Permission.INGESTION_CONTROL)


@pytest.mark.parametrize(
    "updates",
    [
        {"exp": 1},
        {"iss": "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_Else"},
        {"client_id": "other-client"},
        {"token_use": "id"},
        {"sub": ""},
        {"iat": "invalid"},
        {"nbf": int(time.time()) + 3600},
    ],
)
def test_invalid_access_claims_are_rejected(auth_material: Any, updates: dict[str, Any]) -> None:
    service, key, _ = auth_material
    with pytest.raises(AuthenticationError):
        service.authenticate(_token(key, _claims(**updates)))


@pytest.mark.parametrize("missing", ["iss", "client_id", "token_use", "sub", "iat", "exp"])
def test_required_claims_are_enforced(auth_material: Any, missing: str) -> None:
    service, key, _ = auth_material
    claims = _claims()
    del claims[missing]
    with pytest.raises(AuthenticationError):
        service.authenticate(_token(key, claims))


def test_invalid_signature_unknown_key_and_unsigned_token(auth_material: Any) -> None:
    service, key, _ = auth_material
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for token in (
        _token(other_key, _claims()),
        _token(key, _claims(), kid="unknown"),
        jwt.encode(_claims(), key="", algorithm="none", headers={"kid": "local-test-key"}),
        "not.a.jwt",
    ):
        with pytest.raises(AuthenticationError):
            service.authenticate(token)


@pytest.mark.parametrize("groups", [None, [], ["Unknown"], ["User", "Unknown"], "Admin", [42]])
def test_invalid_groups_are_rejected(auth_material: Any, groups: Any) -> None:
    service, key, _ = auth_material
    with pytest.raises(AuthorizationError):
        service.authenticate(_token(key, _claims(**{"cognito:groups": groups})))


def test_admin_permission_does_not_grant_cross_tenant_access(auth_material: Any) -> None:
    service, key, _ = auth_material
    admin = service.authenticate(_token(key, _claims(**{"cognito:groups": ["Admin"]})))
    assert service.require_permission(admin, Permission.INGESTION_CONTROL) is admin
    with pytest.raises(AuthorizationError):
        service.require_tenant(admin, "tenant-b")


def test_missing_membership_fails_closed(auth_material: Any) -> None:
    service, key, memberships = auth_material
    memberships.membership = None
    with pytest.raises(AuthorizationError):
        service.authenticate(_token(key, _claims()))


def test_invalid_configuration_and_bounded_jwks() -> None:
    with pytest.raises(AuthenticationConfigurationError):
        AuthenticationService(
            settings=Settings(),
            jwks=StaticJwksProvider(
                {"keys": [{"kty": "RSA", "kid": "k", "alg": "RS256", "use": "sig", "n": "n", "e": "e"}]}
            ),
            memberships=Memberships(),
        )
    with pytest.raises(ValueError):
        StaticJwksProvider({"keys": []})


def test_fastapi_dependencies_are_opt_in_and_sanitized(auth_material: Any) -> None:
    service, key, _ = auth_material
    app = FastAPI()
    app.state.authentication_service = service

    @app.get("/offline-user")
    def user_route(
        principal: Annotated[Any, Depends(resolve_trusted_principal)],
    ) -> dict[str, str]:
        return {"tenant": principal.access_context.tenant_id}

    @app.get("/offline-admin")
    def admin_route(user: Annotated[Any, Depends(require_admin)]) -> dict[str, str]:
        return {"subject": user.identity.subject}

    client = TestClient(app)
    assert client.get("/offline-user").status_code == 401
    token = _token(key, _claims())
    assert client.get("/offline-user", headers={"Authorization": f"Bearer {token}"}).json() == {
        "tenant": "tenant-a"
    }
    assert client.get("/offline-admin", headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_no_service_is_created_automatically() -> None:
    app = FastAPI()

    @app.get("/offline-auth")
    def auth_route(user: Annotated[Any, Depends(require_authenticated)]) -> dict[str, str]:
        return {"subject": user.identity.subject}

    assert TestClient(app).get("/offline-auth").status_code == 503
