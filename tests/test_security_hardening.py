"""Offline Phase 3C tests for security policy, JWKS rotation, and membership state."""

from __future__ import annotations

import json
import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.utils import base64url_encode

import main
from auth.jwks import JwksHttpResponse, JwksProviderError, RotatingJwksProvider, StaticJwksProvider
from auth.models import MembershipStatus, Permission, Role, TenantMembership
from auth.service import AuthenticationService, AuthorizationError
from config import Settings

ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool"


class FakeClock:
    def __init__(self, value: float = 0.0) -> None:
        self.value = value

    def now(self) -> float:
        return self.value


class FakeTransport:
    def __init__(self, responses: list[JwksHttpResponse | Exception]) -> None:
        self.responses = responses
        self.requests: list[dict[str, Any]] = []

    def get(self, url: str, *, timeout_seconds: int, max_bytes: int) -> JwksHttpResponse:
        self.requests.append({"url": url, "timeout_seconds": timeout_seconds, "max_bytes": max_bytes})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class MembershipRepository:
    def __init__(self, membership: TenantMembership | None) -> None:
        self.membership = membership
        self.calls: list[tuple[str, str]] = []
        self.error: Exception | None = None

    def resolve(self, subject: str, issuer: str) -> TenantMembership | None:
        self.calls.append((subject, issuer))
        if self.error is not None:
            raise self.error
        return self.membership


def _settings(**overrides: Any) -> Settings:
    values = {
        "auth_enabled": True,
        "cognito_region": "us-east-1",
        "cognito_user_pool_id": "us-east-1_TestPool",
        "cognito_app_client_id": "local-test-client",
        "cognito_issuer": ISSUER,
        "cognito_jwks_refresh_enabled": True,
        "cognito_jwks_cache_seconds": 10,
        "cognito_jwks_min_refresh_seconds": 2,
    }
    values.update(overrides)
    return Settings(**values)


def _jwk(key: Any, kid: str) -> dict[str, str]:
    numbers = key.public_key().public_numbers()
    return {
        "kid": kid,
        "kty": "RSA",
        "alg": "RS256",
        "use": "sig",
        "n": base64url_encode(numbers.n.to_bytes(256, "big")).decode(),
        "e": base64url_encode(numbers.e.to_bytes(3, "big")).decode(),
    }


def _membership(**overrides: Any) -> TenantMembership:
    values = {
        "tenant_id": "tenant-a",
        "owner_id": "owner-a",
        "subject": "subject-a",
        "issuer": ISSUER,
        "tenant_scopes": frozenset({"tenant-a"}),
        "administrative_permissions": frozenset({Permission.MONITORING}),
    }
    values.update(overrides)
    return TenantMembership(**values)


def _token(key: Any, **updates: Any) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "client_id": "local-test-client",
        "token_use": "access",
        "sub": "subject-a",
        "iat": now,
        "exp": now + 300,
        "cognito:groups": ["User"],
    }
    claims.update(updates)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "kid-a"})


def test_jwks_refresh_is_lazy_cached_and_rotates() -> None:
    key_a = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_b = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    transport = FakeTransport(
        [
            JwksHttpResponse(200, json.dumps({"keys": [_jwk(key_a, "kid-a")]}).encode()),
            JwksHttpResponse(200, json.dumps({"keys": [_jwk(key_b, "kid-b")]}).encode()),
        ]
    )
    clock = FakeClock()
    provider = RotatingJwksProvider(settings=_settings(), transport=transport, clock=clock)

    assert transport.requests == []
    assert provider.get_key("kid-a") is not None
    assert provider.get_key("kid-a") is not None
    assert len(transport.requests) == 1
    assert transport.requests[0]["url"] == f"{ISSUER}/.well-known/jwks.json"
    assert provider.get_key("unknown") is None
    assert len(transport.requests) == 1

    clock.value = 11
    assert provider.get_key("kid-b") is not None
    assert len(transport.requests) == 2


def test_jwks_refresh_fails_closed_and_rate_limits_unknown_kids() -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    transport = FakeTransport(
        [
            JwksHttpResponse(200, json.dumps({"keys": [_jwk(key, "kid-a")]}).encode()),
            RuntimeError("network detail"),
        ]
    )
    clock = FakeClock()
    provider = RotatingJwksProvider(settings=_settings(), transport=transport, clock=clock)

    assert provider.get_key("kid-a") is not None
    assert provider.get_key("unknown") is None
    assert len(transport.requests) == 1
    clock.value = 11
    with pytest.raises(JwksProviderError):
        provider.get_key("unknown")
    assert len(transport.requests) == 2


@pytest.mark.parametrize(
    "jwks",
    [
        {"keys": []},
        {"keys": [{"kid": "a"}, {"kid": "a"}]},
        {"keys": [{"kid": "a", "kty": "EC", "alg": "RS256", "use": "sig", "n": "n", "e": "e"}]},
        {"keys": [{"kid": "a", "kty": "RSA", "alg": "ES256", "use": "sig", "n": "n", "e": "e"}]},
    ],
)
def test_jwks_rejects_untrusted_entries(jwks: dict[str, Any]) -> None:
    with pytest.raises(JwksProviderError):
        StaticJwksProvider(jwks)


def test_membership_must_match_verified_subject_issuer_and_active_state() -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwks = StaticJwksProvider({"keys": [_jwk(key, "kid-a")]})
    for membership in (
        _membership(status=MembershipStatus.DISABLED),
        _membership(subject="different"),
        _membership(issuer="https://issuer.example"),
        _membership(tenant_scopes=frozenset({"tenant-b"})),
    ):
        service = AuthenticationService(
            settings=_settings(),
            jwks=jwks,
            memberships=MembershipRepository(membership),
        )
        with pytest.raises(AuthorizationError):
            service.authenticate(_token(key))


def test_membership_repository_failure_and_cross_tenant_admin_fail_closed() -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    repository = MembershipRepository(
        _membership(administrative_permissions=frozenset({Permission.MONITORING}))
    )
    service = AuthenticationService(
        settings=_settings(),
        jwks=StaticJwksProvider({"keys": [_jwk(key, "kid-a")]}),
        memberships=repository,
    )
    user = service.authenticate(_token(key, **{"cognito:groups": ["Admin"]}))
    with pytest.raises(AuthorizationError):
        service.require_tenant(user, "tenant-b")
    repository.error = RuntimeError("database unavailable")
    with pytest.raises(AuthorizationError):
        service.authenticate(_token(key))


def test_persisted_membership_role_must_match_verified_cognito_group() -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    service = AuthenticationService(
        settings=_settings(),
        jwks=StaticJwksProvider({"keys": [_jwk(key, "kid-a")]}),
        memberships=MembershipRepository(_membership(role=Role.USER)),
    )
    with pytest.raises(AuthorizationError):
        service.authenticate(_token(key, **{"cognito:groups": ["Admin"]}))


def test_malformed_jwks_refresh_response_fails_closed() -> None:
    transport = FakeTransport([JwksHttpResponse(200, b"not-json")])
    provider = RotatingJwksProvider(
        settings=_settings(),
        transport=transport,
        clock=FakeClock(),
    )

    with pytest.raises(JwksProviderError):
        provider.get_key("kid-a")
    assert len(transport.requests) == 1


def test_legacy_sensitive_routes_lock_when_auth_is_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    app = main.create_app(_settings())
    client = TestClient(app, raise_server_exceptions=False)

    assert client.get("/health").status_code == 200
    assert client.post("/chat", json={"message": "research"}).status_code == 503
    assert client.get("/research?topic=research").status_code == 503

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    auth = AuthenticationService(
        settings=_settings(),
        jwks=StaticJwksProvider({"keys": [_jwk(key, "kid-a")]}),
        memberships=MembershipRepository(_membership()),
    )
    monkeypatch.setattr(
        main,
        "run_agent",
        lambda _: type("Result", (), {"report": "safe", "job_id": "job-1"})(),
    )
    authenticated = TestClient(main.create_app(_settings(), authentication_service=auth))
    response = authenticated.post(
        "/chat",
        json={"message": "research"},
        headers={"Authorization": f"Bearer {_token(key)}"},
    )
    assert response.status_code == 200


def test_legacy_routes_remain_available_only_when_auth_is_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        main,
        "run_agent",
        lambda _: type("Result", (), {"report": "safe", "job_id": "job-1"})(),
    )
    client = TestClient(main.create_app(Settings()))
    assert client.post("/chat", json={"message": "research"}).status_code == 200
