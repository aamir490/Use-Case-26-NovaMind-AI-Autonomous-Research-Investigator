"""Offline OAuth, opaque-session, and role-reconciliation security tests."""

from __future__ import annotations

from dataclasses import replace

import pytest

from auth.authorization import RoleReconciliationError, reconcile_roles
from auth.models import (
    AuthenticatedUser,
    MembershipStatus,
    Permission,
    Role,
    TenantMembership,
    VerifiedIdentity,
)
from auth.oauth import (
    OAuthCallbackError,
    OAuthSecurityError,
    OAuthTransaction,
    OAuthTransactionManager,
    create_code_challenge,
    generate_code_verifier,
    generate_nonce,
    generate_state,
)
from auth.session import (
    AUTH_RESPONSE_HEADERS,
    SessionCookiePolicy,
    SessionExpiredError,
    SessionNotFoundError,
    SessionRecord,
    SessionRevokedError,
    SessionSecurityError,
    SessionService,
    build_session_cookie,
    build_session_deletion_cookie,
    generate_csrf_token,
    validate_csrf_token,
    validate_origin,
)
from rag.agentic import VerifiedPrincipal
from rag.models import TrustedAccessContext

ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool"
REDIRECT_URI = "https://app.example.com/oauth/callback"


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


class MismatchedOAuthStore(FakeOAuthStore):
    """Fake a faulty repository that consumes one state but returns another."""

    def consume(self, state: str) -> OAuthTransaction | None:
        transaction = super().consume(state)
        if transaction is None:
            return None
        returned_state = "B" * 43 if transaction.state != "B" * 43 else "C" * 43
        return replace(transaction, state=returned_state)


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
            raise AssertionError("old session was not present")
        del self.records[old_session_id]
        self.create(new_record)

    def touch(self, session_id: str, *, last_seen_at: float) -> None:
        record = self.records.get(session_id)
        if record is None:
            raise AssertionError("session was not present")
        self.records[session_id] = replace(record, last_seen_at=last_seen_at)

    def revoke(self, session_id: str, *, revoked_at: float) -> None:
        record = self.records.get(session_id)
        if record is not None:
            self.records[session_id] = replace(record, revoked_at=revoked_at)


def _user(
    *,
    role: Role = Role.USER,
    subject: str = "subject-a",
    tenant_id: str = "tenant-a",
    owner_id: str = "owner-a",
    status: MembershipStatus = MembershipStatus.ACTIVE,
    authenticated: bool = True,
) -> AuthenticatedUser:
    membership = TenantMembership(
        tenant_id=tenant_id,
        owner_id=owner_id,
        subject=subject,
        issuer=ISSUER,
        status=status,
        tenant_scopes=frozenset({tenant_id}),
        administrative_permissions=(
            frozenset({Permission.MONITORING, Permission.INGESTION_CONTROL})
            if role is Role.ADMIN
            else frozenset()
        ),
    )
    return AuthenticatedUser(
        identity=VerifiedIdentity(
            subject=subject,
            issuer=ISSUER,
            client_id="client-id",
            roles=frozenset({role}),
        ),
        principal=VerifiedPrincipal(
            access_context=TrustedAccessContext(
                tenant_id=tenant_id,
                principal_id=subject,
                owner_id=owner_id,
            ),
            authenticated=authenticated,
            issuer=ISSUER,
        ),
        membership=membership,
    )


def _session_service(
    repository: FakeSessionRepository,
    clock: FakeClock,
    identifiers: list[str],
) -> SessionService:
    return SessionService(
        repository=repository,
        clock=clock,
        idle_timeout_seconds=60,
        absolute_timeout_seconds=300,
        session_id_factory=lambda: identifiers.pop(0),
    )


def test_pkce_uses_rfc7636_s256_and_random_transaction_values() -> None:
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"

    assert create_code_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    assert len(generate_code_verifier()) >= 43
    assert generate_state() != generate_state()
    assert generate_nonce() != generate_nonce()


def test_oauth_transaction_builds_pkce_request_and_is_single_use() -> None:
    store = FakeOAuthStore()
    clock = FakeClock()
    manager = OAuthTransactionManager(
        store=store,
        allowed_redirect_uris={REDIRECT_URI},
        clock=clock,
        transaction_ttl_seconds=60,
    )

    request = manager.begin(REDIRECT_URI)
    assert request.redirect_uri == REDIRECT_URI
    assert request.code_challenge_method == "S256"
    assert request.state in store.records

    transaction = manager.consume_callback(
        state=request.state,
        redirect_uri=REDIRECT_URI,
        code="authorization-code",
    )
    assert transaction.redirect_uri == REDIRECT_URI
    with pytest.raises(OAuthCallbackError):
        manager.consume_callback(
            state=request.state,
            redirect_uri=REDIRECT_URI,
            code="authorization-code",
        )


def test_oauth_mismatched_consumed_transaction_is_rejected_and_cannot_replay() -> None:
    store = MismatchedOAuthStore()
    manager = OAuthTransactionManager(
        store=store,
        allowed_redirect_uris={REDIRECT_URI},
        clock=FakeClock(),
    )
    request = manager.begin(REDIRECT_URI)

    with pytest.raises(OAuthCallbackError, match="validation failed"):
        manager.consume_callback(
            state=request.state,
            redirect_uri=REDIRECT_URI,
            code="authorization-code",
        )

    assert request.state not in store.records
    with pytest.raises(OAuthCallbackError):
        manager.consume_callback(
            state=request.state,
            redirect_uri=REDIRECT_URI,
            code="authorization-code",
        )


def test_oauth_expiry_redirect_mismatch_and_callback_errors_fail_closed() -> None:
    store = FakeOAuthStore()
    clock = FakeClock()
    manager = OAuthTransactionManager(
        store=store,
        allowed_redirect_uris={REDIRECT_URI},
        clock=clock,
        transaction_ttl_seconds=30,
    )

    with pytest.raises(OAuthSecurityError):
        manager.begin("https://evil.example.com/oauth/callback")

    expired = manager.begin(REDIRECT_URI)
    clock.value += 31
    with pytest.raises(OAuthCallbackError):
        manager.consume_callback(
            state=expired.state,
            redirect_uri=REDIRECT_URI,
            code="authorization-code",
        )

    failed = manager.begin(REDIRECT_URI)
    with pytest.raises(OAuthCallbackError, match="not completed") as error:
        manager.consume_callback(
            state=failed.state,
            redirect_uri=REDIRECT_URI,
            error="access_denied",
            error_description="private provider detail",
        )
    assert "private provider detail" not in str(error.value)
    with pytest.raises(OAuthCallbackError):
        manager.consume_callback(
            state=failed.state,
            redirect_uri=REDIRECT_URI,
            code="authorization-code",
        )


def test_oauth_malformed_state_and_redirect_are_rejected() -> None:
    store = FakeOAuthStore()
    manager = OAuthTransactionManager(
        store=store,
        allowed_redirect_uris={REDIRECT_URI},
    )
    request = manager.begin(REDIRECT_URI)

    with pytest.raises(OAuthCallbackError):
        manager.consume_callback(
            state="malformed",
            redirect_uri=REDIRECT_URI,
            code="authorization-code",
        )
    with pytest.raises(OAuthCallbackError):
        manager.consume_callback(
            state=request.state,
            redirect_uri="https://app.example.com/other",
            code="authorization-code",
        )


def test_session_rotation_replaces_unbound_session_after_login() -> None:
    repository = FakeSessionRepository()
    clock = FakeClock()
    service = _session_service(repository, clock, ["A" * 43, "B" * 43])
    pending = service.create_pending()

    authenticated = service.rotate_after_login(pending.session_id, _user())

    assert authenticated.session_id != pending.session_id
    assert pending.session_id not in repository.records
    assert service.require_bound_user(authenticated.session_id, _user()) == authenticated
    with pytest.raises(SessionSecurityError):
        service.rotate_after_login(authenticated.session_id, _user())


def test_session_repository_identity_mismatches_are_rejected_before_load_or_rotation() -> None:
    repository = FakeSessionRepository()
    clock = FakeClock()
    service = _session_service(repository, clock, ["A" * 43, "B" * 43])
    pending = service.create_pending()
    mismatched_record = replace(pending, session_id="B" * 43)
    repository.records[pending.session_id] = mismatched_record

    with pytest.raises(SessionSecurityError):
        service.load(pending.session_id)
    with pytest.raises(SessionSecurityError):
        service.rotate_after_login(pending.session_id, _user())

    assert repository.records[pending.session_id] == mismatched_record


def test_session_idle_and_absolute_expiry_are_enforced() -> None:
    repository = FakeSessionRepository()
    clock = FakeClock()
    service = _session_service(repository, clock, ["A" * 43, "B" * 43])
    idle_session = service.create_for_user(_user())

    clock.value = 1_061
    with pytest.raises(SessionExpiredError):
        service.load(idle_session.session_id)

    clock.value = 1_000
    absolute_session = service.create_for_user(_user())
    clock.value = 1_300
    with pytest.raises(SessionExpiredError):
        service.load(absolute_session.session_id)


def test_session_revocation_and_missing_records_fail_closed() -> None:
    repository = FakeSessionRepository()
    service = _session_service(repository, FakeClock(), ["A" * 43])
    record = service.create_for_user(_user())

    service.revoke(record.session_id)
    with pytest.raises(SessionRevokedError):
        service.load(record.session_id)
    with pytest.raises(SessionNotFoundError):
        service.load("B" * 43)


def test_session_binding_rejects_missing_or_mismatched_users_without_touching_activity() -> None:
    repository = FakeSessionRepository()
    clock = FakeClock()
    service = _session_service(repository, clock, ["A" * 43, "B" * 43])

    with pytest.raises(SessionSecurityError):
        service.create_for_user(None)  # type: ignore[arg-type]

    record = service.create_for_user(_user())
    original_last_seen_at = repository.records[record.session_id].last_seen_at
    clock.value += 10
    for mismatched_user in (
        _user(subject="subject-b", tenant_id="tenant-b", owner_id="owner-b"),
        _user(owner_id="owner-b"),
        _user(role=Role.ADMIN),
    ):
        with pytest.raises(SessionSecurityError):
            service.require_bound_user(record.session_id, mismatched_user)

    assert repository.records[record.session_id].last_seen_at == original_last_seen_at


def test_matching_session_binding_updates_activity_only_after_validation() -> None:
    repository = FakeSessionRepository()
    clock = FakeClock()
    service = _session_service(repository, clock, ["A" * 43])
    record = service.create_for_user(_user())

    clock.value += 10
    refreshed = service.require_bound_user(record.session_id, _user())

    assert refreshed.last_seen_at == clock.value
    assert repository.records[record.session_id].last_seen_at == clock.value


def test_cookie_origin_csrf_and_cache_contracts_are_secure_by_default() -> None:
    session_id = "A" * 43
    cookie = build_session_cookie(session_id, max_age=300)
    deletion_cookie = build_session_deletion_cookie()
    csrf = generate_csrf_token()

    assert "__Host-novamind_session=" in cookie
    assert "Secure" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert "Path=/" in cookie
    assert "Domain=" not in cookie
    assert "Max-Age=0" in deletion_cookie
    assert "expires=thu, 01 jan 1970 00:00:00 gmt" in deletion_cookie.lower()
    assert AUTH_RESPONSE_HEADERS["Cache-Control"].startswith("no-store")
    validate_csrf_token(csrf, csrf)
    validate_origin("https://app.example.com", {"https://app.example.com"})

    with pytest.raises(SessionSecurityError):
        SessionCookiePolicy(secure=False)
    with pytest.raises(SessionSecurityError):
        validate_origin("https://evil.example.com", {"https://app.example.com"})
    with pytest.raises(SessionSecurityError):
        validate_csrf_token(csrf, "wrong")
    with pytest.raises(SessionSecurityError):
        build_session_cookie("not-a-session")


def test_role_reconciliation_requires_exact_agreement() -> None:
    assert reconcile_roles({Role.USER}, "User") == frozenset({Role.USER})
    assert reconcile_roles({Role.ADMIN}, Role.ADMIN) == frozenset({Role.ADMIN})

    with pytest.raises(RoleReconciliationError):
        reconcile_roles({Role.ADMIN}, Role.USER)
    with pytest.raises(RoleReconciliationError):
        reconcile_roles({Role.USER}, Role.ADMIN)
    with pytest.raises(RoleReconciliationError):
        reconcile_roles({Role.USER, Role.ADMIN}, Role.ADMIN)
    with pytest.raises(RoleReconciliationError):
        reconcile_roles({Role.USER}, None)
