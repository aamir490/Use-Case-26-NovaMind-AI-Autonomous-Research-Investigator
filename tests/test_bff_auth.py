"""Offline integration tests for the optional FastAPI BFF authentication foundation."""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.utils import base64url_encode

from auth.bff import (
    BffAuthConfiguration,
    BffAuthenticationService,
    BffAuthorizationError,
    MembershipAuthorization,
    OAuthCodeExchangeResult,
)
from auth.jwks import StaticJwksProvider
from auth.models import MembershipStatus, Permission, Role, TenantMembership
from auth.oauth import OAuthTransaction, OAuthTransactionManager
from auth.oidc import OidcIdTokenVerifier, OidcVerificationError
from auth.session import SessionRecord, SessionService
from config import Settings
from main import create_app

APP_ORIGIN = "https://app.example.com"
CALLBACK_URI = f"{APP_ORIGIN}/auth/callback"
AUTHORIZATION_ENDPOINT = "https://login.example.com/oauth2/authorize"
CLIENT_ID = "local-test-client"
ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool"


class FakeClock:
    def __init__(self, value: float = 1_000.0) -> None:
        self.value = value

    def now(self) -> float:
        return self.value


class FakeOAuthStore:
    def __init__(self) -> None:
        self.records: dict[str, OAuthTransaction] = {}

    def put(self, transaction: OAuthTransaction) -> None:
        self.records[transaction.state] = transaction

    def consume(self, state: str) -> OAuthTransaction | None:
        return self.records.pop(state, None)


class FakeStateBindings:
    def __init__(self) -> None:
        self.records: dict[str, str] = {}

    def bind(self, *, state: str, pre_auth_session_id: str) -> None:
        if state in self.records:
            raise AssertionError("OAuth state binding was reused")
        self.records[state] = pre_auth_session_id

    def consume(self, state: str) -> str | None:
        return self.records.pop(state, None)


class FakeSessionRepository:
    def __init__(self) -> None:
        self.records: dict[str, SessionRecord] = {}

    def create(self, record: SessionRecord) -> None:
        if record.session_id in self.records:
            raise AssertionError("session identifier was reused")
        self.records[record.session_id] = record

    def get(self, session_id: str) -> SessionRecord | None:
        return self.records.get(session_id)

    def rotate(self, old_session_id: str, new_record: SessionRecord) -> None:
        if old_session_id not in self.records:
            raise AssertionError("old session was unavailable")
        del self.records[old_session_id]
        self.create(new_record)

    def touch(self, session_id: str, *, last_seen_at: float) -> None:
        record = self.records.get(session_id)
        if record is None:
            raise AssertionError("session was unavailable")
        self.records[session_id] = replace(record, last_seen_at=last_seen_at)

    def revoke(self, session_id: str, *, revoked_at: float) -> None:
        record = self.records.get(session_id)
        if record is not None:
            self.records[session_id] = replace(record, revoked_at=revoked_at)


class FakeCodeExchange:
    def __init__(self) -> None:
        self.result: OAuthCodeExchangeResult | Exception | None = None
        self.calls: list[dict[str, str]] = []

    def exchange_code(
        self,
        *,
        code: str,
        code_verifier: str,
        redirect_uri: str,
        client_id: str,
    ) -> OAuthCodeExchangeResult:
        self.calls.append(
            {
                "code": code,
                "code_verifier": code_verifier,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
            }
        )
        if isinstance(self.result, Exception):
            raise self.result
        if self.result is None:
            raise RuntimeError("No offline exchange result was configured.")
        return self.result


class FakeMemberships:
    def __init__(self, authorization: MembershipAuthorization | None) -> None:
        self.authorization = authorization
        self.calls: list[tuple[str, str]] = []

    def resolve(self, subject: str, issuer: str) -> MembershipAuthorization | None:
        self.calls.append((subject, issuer))
        return self.authorization


@dataclass
class BffMaterial:
    service: BffAuthenticationService
    clock: FakeClock
    oauth_store: FakeOAuthStore
    state_bindings: FakeStateBindings
    sessions: FakeSessionRepository
    exchange: FakeCodeExchange
    memberships: FakeMemberships
    signing_key: Any


def _jwk(key: Any) -> dict[str, str]:
    numbers = key.public_key().public_numbers()
    return {
        "kid": "local-test-key",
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
        "status": MembershipStatus.ACTIVE,
        "tenant_scopes": frozenset({"tenant-a"}),
        "administrative_permissions": frozenset({Permission.INGESTION_CONTROL, Permission.MONITORING}),
    }
    values.update(overrides)
    return TenantMembership(**values)


def _id_token(key: Any, *, nonce: str, **updates: Any) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "token_use": "id",
        "sub": "subject-a",
        "nonce": nonce,
        "iat": now,
        "exp": now + 300,
        "cognito:groups": ["User"],
    }
    claims.update(updates)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "local-test-key"})


def _material() -> BffMaterial:
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    oauth_store = FakeOAuthStore()
    state_bindings = FakeStateBindings()
    sessions = FakeSessionRepository()
    exchange = FakeCodeExchange()
    memberships = FakeMemberships(MembershipAuthorization(_membership(), Role.USER))
    clock = FakeClock()
    service = BffAuthenticationService(
        configuration=BffAuthConfiguration(
            authorization_endpoint=AUTHORIZATION_ENDPOINT,
            redirect_uri=CALLBACK_URI,
            client_id=CLIENT_ID,
            allowed_origins=frozenset({APP_ORIGIN}),
        ),
        transactions=OAuthTransactionManager(
            store=oauth_store,
            allowed_redirect_uris={CALLBACK_URI},
            clock=clock,
        ),
        state_bindings=state_bindings,
        code_exchange=exchange,
        id_token_verifier=OidcIdTokenVerifier(
            issuer=ISSUER,
            client_id=CLIENT_ID,
            jwks=StaticJwksProvider({"keys": [_jwk(signing_key)]}),
            user_group="User",
            admin_group="Admin",
        ),
        sessions=SessionService(
            repository=sessions,
            clock=clock,
            idle_timeout_seconds=60,
            absolute_timeout_seconds=300,
            session_id_factory=iter(["A" * 43, "B" * 43, "C" * 43]).__next__,
        ),
        memberships=memberships,
    )
    return BffMaterial(
        service=service,
        clock=clock,
        oauth_store=oauth_store,
        state_bindings=state_bindings,
        sessions=sessions,
        exchange=exchange,
        memberships=memberships,
        signing_key=signing_key,
    )


def _client(material: BffMaterial) -> TestClient:
    return TestClient(
        create_app(
            Settings(auth_enabled=True),
            bff_authentication_service=material.service,
            enable_bff_auth_routes=True,
        ),
        base_url=APP_ORIGIN,
        raise_server_exceptions=False,
    )


def _login(client: TestClient, material: BffMaterial) -> tuple[str, str]:
    start = client.get("/auth/login", follow_redirects=False)
    assert start.status_code == 303
    query = parse_qs(urlsplit(start.headers["location"]).query)
    state = query["state"][0]
    pre_auth_session_id = client.cookies[material.service.cookie_name]
    transaction = material.oauth_store.records[state]
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [CALLBACK_URI]
    assert query["nonce"] == [transaction.nonce]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"]
    material.exchange.result = OAuthCodeExchangeResult(
        _id_token(material.signing_key, nonce=transaction.nonce)
    )
    callback = client.get(
        "/auth/callback",
        params={"state": state, "code": "authorization-code"},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    return pre_auth_session_id, client.cookies[material.service.cookie_name]


def test_oidc_verification_requires_signature_issuer_audience_expiry_and_nonce() -> None:
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = OidcIdTokenVerifier(
        issuer=ISSUER,
        client_id=CLIENT_ID,
        jwks=StaticJwksProvider({"keys": [_jwk(signing_key)]}),
        user_group="User",
        admin_group="Admin",
    )
    nonce = "N" * 43

    identity = verifier.verify(_id_token(signing_key, nonce=nonce), expected_nonce=nonce)
    assert identity.subject == "subject-a"
    assert identity.roles == frozenset({Role.USER})

    invalid_tokens = (
        _id_token(signing_key, nonce=nonce, iss="https://issuer.example.com/other"),
        _id_token(signing_key, nonce=nonce, aud="another-client"),
        _id_token(signing_key, nonce=nonce, exp=1),
        _id_token(signing_key, nonce="M" * 43),
    )
    for token in invalid_tokens:
        with pytest.raises(OidcVerificationError):
            verifier.verify(token, expected_nonce=nonce)

    forged_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(OidcVerificationError):
        verifier.verify(_id_token(forged_key, nonce=nonce), expected_nonce=nonce)


def test_bff_login_callback_rotates_session_and_revalidates_membership() -> None:
    material = _material()
    client = _client(material)

    pre_auth_session_id, session_id = _login(client, material)

    assert pre_auth_session_id != session_id
    assert pre_auth_session_id not in material.sessions.records
    assert session_id in material.sessions.records
    assert material.exchange.calls[0]["code"] == "authorization-code"
    assert material.exchange.calls[0]["client_id"] == CLIENT_ID
    status_response = client.get("/auth/session-status")

    assert status_response.status_code == 200
    assert status_response.headers["cache-control"].startswith("no-store")
    assert status_response.json()["authenticated"] is True
    assert status_response.json()["role"] == Role.USER.value
    assert len(status_response.json()["csrf_token"]) >= 32
    assert material.memberships.calls == [("subject-a", ISSUER), ("subject-a", ISSUER)]


def test_bff_callback_requires_state_bound_to_the_pre_auth_session_and_replay_fails() -> None:
    material = _material()
    client = _client(material)
    start = client.get("/auth/login", follow_redirects=False)
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    material.state_bindings.records[state] = "Z" * 43

    response = client.get(
        "/auth/callback",
        params={"state": state, "code": "authorization-code"},
        follow_redirects=False,
    )

    assert response.status_code == 401
    assert material.exchange.calls == []
    assert state not in material.oauth_store.records
    assert state not in material.state_bindings.records
    replay = client.get(
        "/auth/callback",
        params={"state": state, "code": "authorization-code"},
        follow_redirects=False,
    )
    assert replay.status_code == 401


def test_bff_code_exchange_failure_is_sanitized_and_never_authenticates() -> None:
    material = _material()
    client = _client(material)
    start = client.get("/auth/login", follow_redirects=False)
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    pre_auth_session_id = client.cookies[material.service.cookie_name]
    material.exchange.result = RuntimeError("provider detail must remain private")

    response = client.get(
        "/auth/callback",
        params={"state": state, "code": "authorization-code"},
        follow_redirects=False,
    )

    assert response.status_code == 503
    assert "provider detail" not in response.text
    assert material.sessions.records[pre_auth_session_id].binding is None
    assert state not in material.oauth_store.records
    assert state not in material.state_bindings.records


def test_bff_logout_requires_trusted_origin_and_session_bound_csrf_token() -> None:
    material = _material()
    client = _client(material)
    _, session_id = _login(client, material)
    csrf_token = client.get("/auth/session-status").json()["csrf_token"]

    cross_origin = client.post(
        "/auth/logout",
        headers={"Origin": "https://attacker.example", "X-CSRF-Token": csrf_token},
    )
    invalid_csrf = client.post(
        "/auth/logout",
        headers={"Origin": APP_ORIGIN, "X-CSRF-Token": "invalid"},
    )

    assert cross_origin.status_code == 403
    assert invalid_csrf.status_code == 403
    assert material.sessions.records[session_id].revoked_at is None

    logout = client.post(
        "/auth/logout",
        headers={"Origin": APP_ORIGIN, "X-CSRF-Token": csrf_token},
    )

    assert logout.status_code == 204
    assert "Max-Age=0" in logout.headers["set-cookie"]
    assert material.sessions.records[session_id].revoked_at is not None
    assert client.get("/auth/session-status").json() == {"authenticated": False}


def test_bff_expired_session_is_not_authenticated() -> None:
    material = _material()
    client = _client(material)
    _, session_id = _login(client, material)
    material.clock.value += 61

    response = client.get("/auth/session-status")

    assert response.json() == {"authenticated": False}
    assert material.sessions.records[session_id].revoked_at is not None


def test_bff_fails_closed_for_fresh_membership_role_and_tenant_changes() -> None:
    material = _material()
    client = _client(material)
    _, session_id = _login(client, material)

    with pytest.raises(BffAuthorizationError):
        material.service.require_admin(session_id)

    material.memberships.authorization = MembershipAuthorization(_membership(), Role.ADMIN)
    assert client.get("/auth/session-status").json() == {"authenticated": False}

    material.memberships.authorization = MembershipAuthorization(_membership(owner_id="owner-b"), Role.USER)
    assert client.get("/auth/session-status").json() == {"authenticated": False}

    material.memberships.authorization = MembershipAuthorization(
        _membership(tenant_id="tenant-b", owner_id="owner-b", tenant_scopes=frozenset({"tenant-b"})),
        Role.USER,
    )
    assert client.get("/auth/session-status").json() == {"authenticated": False}

    material.memberships.authorization = None
    assert client.get("/auth/session-status").json() == {"authenticated": False}


def test_bff_routes_remain_absent_without_explicit_reviewed_composition() -> None:
    assert TestClient(create_app(Settings(auth_enabled=True))).get("/auth/login").status_code == 404

    with pytest.raises(ValueError, match="explicit reviewed composition"):
        create_app(
            Settings(auth_enabled=False),
            bff_authentication_service=_material().service,
            enable_bff_auth_routes=True,
        )
