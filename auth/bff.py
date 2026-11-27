"""Injected, fail-closed BFF authentication orchestration contracts.

This module deliberately contains no HTTP client, Cognito SDK client, durable
repository implementation, or application startup wiring. A reviewed runtime
composition must inject each trusted boundary before FastAPI may mount its
routes.
"""

from __future__ import annotations

import hmac
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlencode, urlsplit

from auth.authorization import RoleReconciliationError, reconcile_roles
from auth.models import (
    AuthenticatedUser,
    MembershipStatus,
    Permission,
    Role,
    TenantMembership,
    VerifiedIdentity,
)
from auth.oauth import OAuthAuthorizationRequest, OAuthCallbackError, OAuthTransactionManager
from auth.oidc import OidcIdTokenVerifier, OidcVerificationError, VerifiedOidcIdentity
from auth.session import (
    SessionCookiePolicy,
    SessionSecurityError,
    SessionService,
    build_session_cookie,
    build_session_deletion_cookie,
    validate_csrf_token,
    validate_origin,
)
from rag.agentic import VerifiedPrincipal
from rag.models import TrustedAccessContext


class BffAuthenticationError(ValueError):
    """A sanitized browser authentication flow failure."""


class BffAuthorizationError(BffAuthenticationError):
    """A session cannot establish current authorized access."""


class BffAuthenticationUnavailableError(BffAuthenticationError):
    """A trusted injected BFF dependency is unavailable."""


class OAuthCodeExchangeClient(Protocol):
    """Future server-only OAuth code-exchange boundary."""

    def exchange_code(
        self,
        *,
        code: str,
        code_verifier: str,
        redirect_uri: str,
        client_id: str,
    ) -> OAuthCodeExchangeResult: ...


class OAuthStateBindingStore(Protocol):
    """Bind a one-time OAuth state to one server-side pre-auth session."""

    def bind(self, *, state: str, pre_auth_session_id: str) -> None: ...

    def consume(self, state: str) -> str | None: ...


class FreshMembershipRepository(Protocol):
    """Resolve current server-owned membership for a verified identity."""

    def resolve(self, subject: str, issuer: str) -> MembershipAuthorization | None: ...


@dataclass(frozen=True, slots=True)
class OAuthCodeExchangeResult:
    """Only the ID token needed for immediate verification is modeled here."""

    id_token: str

    def __post_init__(self) -> None:
        if not isinstance(self.id_token, str) or not self.id_token or len(self.id_token) > 16_384:
            raise ValueError("OAuth code exchange result is invalid.")


@dataclass(frozen=True, slots=True)
class MembershipAuthorization:
    """Fresh persistent membership plus its independently stored role."""

    membership: TenantMembership
    role: Role

    def __post_init__(self) -> None:
        if not isinstance(self.membership, TenantMembership) or not isinstance(self.role, Role):
            raise ValueError("Membership authorization is invalid.")


@dataclass(frozen=True, slots=True)
class BffAuthConfiguration:
    """Reviewed, server-side-only browser authentication configuration."""

    authorization_endpoint: str
    redirect_uri: str
    client_id: str
    allowed_origins: frozenset[str]
    post_login_path: str = "/"
    cookie_policy: SessionCookiePolicy = field(default_factory=SessionCookiePolicy)
    session_cookie_max_age_seconds: int = 28_800

    def __post_init__(self) -> None:
        _validate_authorization_endpoint(self.authorization_endpoint)
        redirect_origin = _validate_redirect_uri(self.redirect_uri)
        if not isinstance(self.client_id, str) or not self.client_id.strip() or len(self.client_id) > 256:
            raise ValueError("BFF client ID is invalid.")
        if not isinstance(self.allowed_origins, frozenset) or not self.allowed_origins:
            raise ValueError("BFF allowed origins are invalid.")
        for origin in self.allowed_origins:
            validate_origin(origin, self.allowed_origins)
        if redirect_origin not in self.allowed_origins:
            raise ValueError("BFF redirect URI origin is not allowed.")
        _validate_local_path(self.post_login_path)
        if not isinstance(self.cookie_policy, SessionCookiePolicy):
            raise ValueError("BFF cookie policy is invalid.")
        if (
            type(self.session_cookie_max_age_seconds) is not int
            or not 60 <= self.session_cookie_max_age_seconds <= 604_800
        ):
            raise ValueError("BFF cookie lifetime is invalid.")


@dataclass(frozen=True, slots=True)
class LoginStart:
    """Server-created browser bootstrap state; no token material is exposed."""

    authorization_url: str
    pre_auth_session_id: str


@dataclass(frozen=True, slots=True)
class AuthenticatedBrowserSession:
    """Trusted current session information for same-origin BFF responses."""

    user: AuthenticatedUser
    csrf_token: str
    session_cookie: str


class BffAuthenticationService:
    """Compose reviewed, injected authentication boundaries without I/O at import."""

    def __init__(
        self,
        *,
        configuration: BffAuthConfiguration,
        transactions: OAuthTransactionManager,
        state_bindings: OAuthStateBindingStore,
        code_exchange: OAuthCodeExchangeClient,
        id_token_verifier: OidcIdTokenVerifier,
        sessions: SessionService,
        memberships: FreshMembershipRepository,
    ) -> None:
        if configuration.client_id != id_token_verifier.client_id:
            raise ValueError("BFF client configuration is inconsistent.")
        self._configuration = configuration
        self._transactions = transactions
        self._state_bindings = state_bindings
        self._code_exchange = code_exchange
        self._id_token_verifier = id_token_verifier
        self._sessions = sessions
        self._memberships = memberships

    @property
    def cookie_name(self) -> str:
        return self._configuration.cookie_policy.name

    @property
    def post_login_path(self) -> str:
        return self._configuration.post_login_path

    def start_login(self) -> LoginStart:
        """Create a bound pre-auth session and safe Cognito authorization redirect."""

        pending_session_id: str | None = None
        try:
            pending = self._sessions.create_pending()
            pending_session_id = pending.session_id
            request = self._transactions.begin(self._configuration.redirect_uri)
            self._state_bindings.bind(
                state=request.state,
                pre_auth_session_id=pending.session_id,
            )
        except Exception as exc:
            if pending_session_id is not None:
                self._safe_revoke(pending_session_id)
            raise BffAuthenticationUnavailableError("Authentication is unavailable.") from exc
        return LoginStart(
            authorization_url=self._authorization_url(request),
            pre_auth_session_id=pending.session_id,
        )

    def complete_login(
        self,
        *,
        pre_auth_session_id: str,
        state: str,
        code: str | None = None,
        error: str | None = None,
        error_description: str | None = None,
        error_uri: str | None = None,
    ) -> AuthenticatedBrowserSession:
        """Consume state, verify an ID token, reconcile membership, and rotate."""

        try:
            transaction = self._transactions.consume_callback(
                state=state,
                redirect_uri=self._configuration.redirect_uri,
                code=code,
                error=error,
                error_description=error_description,
                error_uri=error_uri,
            )
        except OAuthCallbackError as exc:
            self._discard_state_binding(state)
            raise BffAuthenticationError("Authentication failed.") from exc
        except Exception as exc:
            self._discard_state_binding(state)
            raise BffAuthenticationUnavailableError("Authentication is unavailable.") from exc
        bound_session_id = self._consume_state_binding(state)
        if not _matching_session_id(bound_session_id, pre_auth_session_id):
            raise BffAuthenticationError("Authentication failed.")
        try:
            pending = self._sessions.load(pre_auth_session_id)
        except SessionSecurityError as exc:
            raise BffAuthenticationError("Authentication failed.") from exc
        except Exception as exc:
            raise BffAuthenticationUnavailableError("Authentication is unavailable.") from exc
        if pending.binding is not None:
            raise BffAuthenticationError("Authentication failed.")
        if not isinstance(code, str):
            raise BffAuthenticationError("Authentication failed.")
        try:
            exchanged = self._code_exchange.exchange_code(
                code=code,
                code_verifier=transaction.code_verifier,
                redirect_uri=transaction.redirect_uri,
                client_id=self._configuration.client_id,
            )
        except Exception as exc:
            raise BffAuthenticationUnavailableError("Authentication is unavailable.") from exc
        if not isinstance(exchanged, OAuthCodeExchangeResult):
            raise BffAuthenticationUnavailableError("Authentication is unavailable.")
        try:
            identity = self._id_token_verifier.verify(
                exchanged.id_token,
                expected_nonce=transaction.nonce,
            )
        except OidcVerificationError as exc:
            raise BffAuthenticationError("Authentication failed.") from exc
        user = self._fresh_authenticated_user(identity)
        try:
            session = self._sessions.rotate_after_login(pre_auth_session_id, user)
        except SessionSecurityError as exc:
            raise BffAuthenticationError("Authentication failed.") from exc
        except Exception as exc:
            raise BffAuthenticationUnavailableError("Authentication is unavailable.") from exc
        if session.csrf_token is None:
            raise BffAuthenticationUnavailableError("Authentication is unavailable.")
        return AuthenticatedBrowserSession(
            user=user,
            csrf_token=session.csrf_token,
            session_cookie=self._session_cookie(session.session_id),
        )

    def session_status(self, session_id: str) -> AuthenticatedBrowserSession:
        """Revalidate current membership before accepting an opaque session."""

        try:
            record = self._sessions.load(session_id)
        except SessionSecurityError as exc:
            raise BffAuthenticationError("Authentication failed.") from exc
        except Exception as exc:
            raise BffAuthenticationUnavailableError("Authentication is unavailable.") from exc
        if record.binding is None:
            raise BffAuthenticationError("Authentication failed.")
        if record.binding.issuer != self._id_token_verifier.issuer:
            raise BffAuthenticationError("Authentication failed.")
        identity = _identity_from_binding(
            subject=record.binding.subject,
            issuer=record.binding.issuer,
            client_id=self._configuration.client_id,
            roles=record.binding.roles,
        )
        user = self._fresh_authenticated_user(identity)
        try:
            refreshed = self._sessions.require_bound_user(session_id, user)
        except SessionSecurityError as exc:
            raise BffAuthenticationError("Authentication failed.") from exc
        except Exception as exc:
            raise BffAuthenticationUnavailableError("Authentication is unavailable.") from exc
        if refreshed.csrf_token is None:
            raise BffAuthenticationError("Authentication failed.")
        return AuthenticatedBrowserSession(
            user=user,
            csrf_token=refreshed.csrf_token,
            session_cookie=self._session_cookie(refreshed.session_id),
        )

    def logout(self, *, session_id: str, origin: str, csrf_token: str) -> None:
        """Require same-origin CSRF proof before revoking an active browser session."""

        try:
            validate_origin(origin, self._configuration.allowed_origins)
            record = self._sessions.load(session_id)
            if record.binding is None or record.csrf_token is None:
                raise BffAuthenticationError("Authentication failed.")
            validate_csrf_token(record.csrf_token, csrf_token)
            self._sessions.revoke(session_id)
        except BffAuthenticationError:
            raise
        except SessionSecurityError as exc:
            raise BffAuthenticationError("Authentication failed.") from exc
        except Exception as exc:
            raise BffAuthenticationUnavailableError("Authentication is unavailable.") from exc

    def require_user(self, session_id: str) -> AuthenticatedUser:
        """Future dependency helper retaining fresh membership validation."""

        return self.session_status(session_id).user

    def require_admin(self, session_id: str) -> AuthenticatedUser:
        """Future dependency helper for exact role and trusted admin permissions."""

        user = self.require_user(session_id)
        if user.identity.roles != frozenset({Role.ADMIN}) or not user.permits(Permission.INGESTION_CONTROL):
            raise BffAuthorizationError("Permission denied.")
        return user

    def deletion_cookie(self) -> str:
        return build_session_deletion_cookie(policy=self._configuration.cookie_policy)

    def session_cookie(self, session_id: str) -> str:
        """Build the opaque cookie for an already server-created session record."""

        return self._session_cookie(session_id)

    def _authorization_url(self, request: OAuthAuthorizationRequest) -> str:
        parameters = urlencode(
            {
                "response_type": "code",
                "client_id": self._configuration.client_id,
                "redirect_uri": request.redirect_uri,
                "scope": "openid",
                "state": request.state,
                "nonce": request.nonce,
                "code_challenge": request.code_challenge,
                "code_challenge_method": request.code_challenge_method,
            }
        )
        return f"{self._configuration.authorization_endpoint}?{parameters}"

    def _consume_state_binding(self, state: str) -> str:
        try:
            bound_session_id = self._state_bindings.consume(state)
        except Exception as exc:
            raise BffAuthenticationUnavailableError("Authentication is unavailable.") from exc
        if not isinstance(bound_session_id, str) or not bound_session_id:
            raise BffAuthenticationError("Authentication failed.")
        return bound_session_id

    def _discard_state_binding(self, state: str) -> None:
        try:
            self._state_bindings.consume(state)
        except Exception:
            pass

    def _fresh_authenticated_user(self, identity: VerifiedOidcIdentity) -> AuthenticatedUser:
        try:
            authorization = self._memberships.resolve(identity.subject, identity.issuer)
        except Exception as exc:
            raise BffAuthenticationUnavailableError("Authentication is unavailable.") from exc
        if not isinstance(authorization, MembershipAuthorization):
            raise BffAuthorizationError("Permission denied.")
        membership = authorization.membership
        if not _valid_membership(membership, identity):
            raise BffAuthorizationError("Permission denied.")
        try:
            roles = reconcile_roles(identity.roles, authorization.role)
            context = TrustedAccessContext(
                tenant_id=membership.tenant_id,
                principal_id=identity.subject,
                owner_id=membership.owner_id,
            )
        except (RoleReconciliationError, ValueError) as exc:
            raise BffAuthorizationError("Permission denied.") from exc
        return AuthenticatedUser(
            identity=VerifiedIdentity(
                subject=identity.subject,
                issuer=identity.issuer,
                client_id=identity.client_id,
                roles=roles,
            ),
            principal=VerifiedPrincipal(
                access_context=context,
                authenticated=True,
                issuer=identity.issuer,
            ),
            membership=membership,
        )

    def _session_cookie(self, session_id: str) -> str:
        try:
            return build_session_cookie(
                session_id,
                policy=self._configuration.cookie_policy,
                max_age=self._configuration.session_cookie_max_age_seconds,
            )
        except SessionSecurityError as exc:
            raise BffAuthenticationUnavailableError("Authentication is unavailable.") from exc

    def _safe_revoke(self, session_id: str) -> None:
        try:
            self._sessions.revoke(session_id)
        except Exception:
            pass


def _validate_authorization_endpoint(endpoint: str) -> str:
    if not isinstance(endpoint, str) or not endpoint:
        raise ValueError("BFF authorization endpoint is invalid.")
    try:
        parsed = urlsplit(endpoint)
    except ValueError as exc:
        raise ValueError("BFF authorization endpoint is invalid.") from exc
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or not parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("BFF authorization endpoint is invalid.")
    return endpoint


def _validate_redirect_uri(redirect_uri: str) -> str:
    if not isinstance(redirect_uri, str) or not redirect_uri:
        raise ValueError("BFF redirect URI is invalid.")
    try:
        parsed = urlsplit(redirect_uri)
    except ValueError as exc:
        raise ValueError("BFF redirect URI is invalid.") from exc
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or not parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("BFF redirect URI is invalid.")
    return f"{parsed.scheme}://{parsed.netloc}"


def _validate_local_path(path: str) -> str:
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//") or "\\" in path:
        raise ValueError("BFF post-login path is invalid.")
    try:
        parsed = urlsplit(path)
    except ValueError as exc:
        raise ValueError("BFF post-login path is invalid.") from exc
    if parsed.scheme or parsed.netloc or parsed.fragment:
        raise ValueError("BFF post-login path is invalid.")
    return path


def _matching_session_id(expected: str, supplied: object) -> bool:
    if not isinstance(expected, str) or not isinstance(supplied, str):
        return False
    try:
        return hmac.compare_digest(expected, supplied)
    except TypeError:
        return False


def _identity_from_binding(
    *,
    subject: str,
    issuer: str,
    client_id: str,
    roles: Iterable[Role],
) -> VerifiedOidcIdentity:
    try:
        normalized_roles = frozenset(roles)
    except (TypeError, ValueError) as exc:
        raise BffAuthenticationError("Authentication failed.") from exc
    if (
        not isinstance(subject, str)
        or not subject.strip()
        or not isinstance(issuer, str)
        or not issuer.strip()
        or len(normalized_roles) != 1
        or any(not isinstance(role, Role) for role in normalized_roles)
    ):
        raise BffAuthenticationError("Authentication failed.")
    return VerifiedOidcIdentity(
        subject=subject,
        issuer=issuer,
        client_id=client_id,
        roles=normalized_roles,
    )


def _valid_membership(membership: object, identity: VerifiedOidcIdentity) -> bool:
    if not isinstance(membership, TenantMembership):
        return False
    return (
        membership.status is MembershipStatus.ACTIVE
        and membership.subject == identity.subject
        and membership.issuer == identity.issuer
        and isinstance(membership.tenant_id, str)
        and bool(membership.tenant_id.strip())
        and isinstance(membership.owner_id, str)
        and bool(membership.owner_id.strip())
        and isinstance(membership.tenant_scopes, frozenset)
        and bool(membership.tenant_scopes)
        and all(isinstance(scope, str) and scope.strip() for scope in membership.tenant_scopes)
        and membership.tenant_id in membership.tenant_scopes
        and isinstance(membership.administrative_permissions, frozenset)
        and all(isinstance(permission, Permission) for permission in membership.administrative_permissions)
    )
